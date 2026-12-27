"""Build an isolated Windows run for Hermes trial step 4."""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRIAL_PLAN = HERE.parent
WORKSPACE = TRIAL_PLAN.parents[2]
COGNIA = WORKSPACE / "cognia"
ARCHIVE = WORKSPACE / "_pkg/private/hermes-trial-1227"
PILOT = ("Q01", "N01", "T01", "B01")
H5_EXTRA = ("Q05", "Q09", "Q13", "Q17")
COGNIA_TOOLS = {"kb_search", "kb_read"}
GIB = 1024**3


def cases_for(selection, plan):
    cases = {}
    for item in plan["answerable"] + plan["unanswerable"]:
        cases[item["id"]] = dict(home="hermes-home", tools="cognia",
                                 q=plan["rule"] + " QUESTION: " + item["ask"])
    for item in plan["notes"]:
        key = item["id"]
        note = plan["note_rule"].format(outbox="<OUTBOX>/" + key, id=key,
                                        date=datetime.date.today().isoformat())
        cases[key] = dict(home="hermes-home", tools="cognia,file", q=note + " TASK: " + item["ask"])
    for item in plan["answerable"][::4] if "rule_without_base" in plan else ():
        cases["B" + item["id"][1:]] = dict(home="home-plain", tools="file",
                                          q=plan["rule_without_base"] + " QUESTION: " + item["ask"])
    presets = dict(pilot=PILOT, rest=[key for key in cases if key not in PILOT], all=list(cases))
    ids = presets.get(selection, selection.split(","))
    seen = set()
    for key in ids:
        if key not in cases:
            raise ValueError(f"unknown case ID {key!r}")
        if key in seen:
            raise ValueError(f"duplicate case ID {key}")
        seen.add(key)
    return [dict(id=key, **cases[key]) for key in ids]


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def ps_string(value):
    return "'" + str(value).replace("'", "''") + "'"


def json_text(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def fake_server(args):
    # Reuse the Step 2 loopback server, readiness file, deadline and wire logs.
    sys.path.insert(0, str(TRIAL_PLAN))
    import fake_openai_tool_server as fake

    class FixedReply(fake.Endpoint):
        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                fake.require(0 < size <= fake.MAX_BODY, "body size")
                raw = self.rfile.read(size)
                self.row["request_bytes"] = len(raw)
                body = json.loads(raw)
                tools = body.get("tools") or []
                self.row["schema_bytes"] = len(fake.encode(tools))
                fake.require(body["model"] == fake.MODEL and not body.get("stream"), "model or stream flag")
            except (ValueError, TypeError, KeyError) as error:
                self.reject(str(error))
                return
            message = dict(role="assistant", content="NOT FOUND")
            finish = "stop"
            if (any(tool.get("function", {}).get("name") == fake.SEARCH for tool in tools)
                    and not any(item.get("role") == "tool" for item in body["messages"])):
                payload = dict(fake.SEARCH_PAYLOAD, query="main pump")
                message["content"] = None
                message["tool_calls"] = [fake.call("search", fake.SEARCH,
                                                   fake.envelope("search", "latest", payload))]
                finish = "tool_calls"
            self.reply(200, dict(id="chatcmpl-step4-fake", object="chat.completion",
                                 created=int(fake.time()), model=fake.MODEL,
                                 choices=[dict(index=0, message=message, finish_reason=finish)]))
            self.row["outcome"] = "accepted"

    fake.Endpoint = FixedReply
    ready, log, seconds = args
    return fake.serve(Path(ready), Path(log), int(seconds))


def tool_list_bytes(args):
    """Measure a compact UTF-8 tools/list array for the two configured MCP tools."""
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    python, data_root = args
    server = StdioServerParameters(
        command=python, env=dict(os.environ),
        args=["-B", "-m", "cognia.cli.main", "--data-root", data_root, "kb", "mcp"],
    )

    async def fetch():
        with anyio.fail_after(35):
            async with stdio_client(server) as streams, ClientSession(*streams) as session:
                await session.discover()
                response = await session.list_tools()
                return [tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                        for tool in response.tools if tool.name in COGNIA_TOOLS]

    listing = anyio.run(fetch)
    if len(listing) != 2 or {tool["name"] for tool in listing} != COGNIA_TOOLS:
        raise ValueError("Cognia did not serve both configured MCP tools")
    print(len(json_text(listing).encode("utf-8")))
    return 0


def build(args):
    if Path(args.questions).name != args.questions:
        raise ValueError(f"--questions names a file in step4: {args.questions}")
    questions = (TRIAL_PLAN / "step4" / args.questions).read_text("utf-8")
    cases = cases_for(args.cases, json.loads(questions))
    fake = args.profile == "fake"
    if fake and len(cases) not in (2, 3):
        raise ValueError("fake requires two or three cases")
    if args.fake_min_free_commit_bytes is not None and not fake:
        raise ValueError("--fake-min-free-commit-bytes requires profile fake")
    if args.fake_case_seconds is not None and not fake:
        raise ValueError("--fake-case-seconds requires profile fake")
    memory_floor = args.fake_min_free_commit_bytes or 4 * GIB
    case_limit = args.fake_case_seconds or 420
    if memory_floor > 2**63 - 1:
        raise ValueError("memory floor exceeds the signed 64-bit range")

    repo = args.worktree.resolve()
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("expected a full tested commit")
    is_pilot = tuple(case["id"] for case in cases) == PILOT
    name = args.run_name or ("fake" if fake else "pilot" if is_pilot else "rest")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", name):
        raise ValueError("run name must use letters, digits, hyphens or underscores")
    if name.lower() in {"con", "prn", "aux", "nul", *(f"{p}{n}" for p in ("com", "lpt") for n in range(10))}:
        raise ValueError("run name is reserved on Windows")
    output = args.output_dir.resolve()
    root = output / name
    if root.exists():
        raise FileExistsError(f"run folder already exists: {root}")
    prior = [path.resolve() for path in args.prior_run]
    if args.cases == "rest" and not prior:
        prior = [output / "pilot"]

    launch = []
    effort = None
    alias, context = "fake-step2", 65536
    server, model = "", ""
    if not fake:
        kit = WORKSPACE / "AI_Agent/localai"
        profile = json.loads((kit / "llm-profiles.json").read_text("utf-8"))[args.profile]
        alias, context = profile["alias"], profile["context"]
        effort = "low" if "low" in profile["efforts"] else None
        launch = profile["args"][:]
        launch[launch.index("-t") + 1] = str(args.threads)
        server, model = (kit / profile[key] for key in ("server", "model"))

    plan = (TRIAL_PLAN / "STEP12.md").read_text("utf-8")
    preparation = re.search(r"```powershell\n(.*?)```", plan, re.S)[1]
    preparation = preparation[preparation.index("$Install = "):]
    preparation = preparation.replace("$Live = '<OWNER-CONFIRMED ABSOLUTE LIVE HOME>'",
                                      "$Live = $LiveHome; if (!$Live) { $Live = $Install }")
    step12_builder = (HERE / "build.py").read_text("utf-8")
    interpreter = re.search(r"installs/[^']+/venv/Scripts/python\.exe", step12_builder)[0]
    preparation = preparation.replace("'<OPERATOR-SUPPLIED ABSOLUTE HERMES INTERPRETER>'",
                                      f'\"$Install/{interpreter}\"')
    preparation = preparation.replace("$FakePy = $Py; ", "")
    if preparation.count("; Assert-HermesIdle") != 1:
        raise ValueError("expected one idle check in the preparation")
    preparation = preparation.replace("; Assert-HermesIdle", "; Wait-HermesIdle")
    if preparation.count("$Cognia = '{{REPOSITORY}}'") != 1:
        raise ValueError("expected one repository path in the preparation")
    preparation = preparation.replace("$Cognia = '{{REPOSITORY}}'", "$Cognia = $Worktree")
    preparation = preparation.replace('$Py = "$Cognia/', f'$Py = "{COGNIA.as_posix()}/')
    preparation = preparation.replace('cognia-search-run/hermes-trial"', 'cognia-search-run/hermes-trial-$RunToken"')
    preparation = preparation.replace('; $L = "$Trial/logs"', "")
    # Use the same fast metadata inventory as the Step 1–2 builder.
    snapshot = re.search(r"lambda m:r'''(function Snapshot.*?)'''", step12_builder, re.S)[1]
    preparation = re.sub(r"(?ms)^function Metadata.*?(?=^if \(!\$HermesPy)", "", preparation)
    preparation = preparation.replace("if (!$HermesPy.StartsWith", snapshot + "\nif (!$HermesPy.StartsWith", 1)
    # Keep the live-root validation and inventory, which follow the old Metadata function.
    inventory = re.search(r"(?ms)^if \(!\[IO.Path\]::IsPathFullyQualified\(\$Live\)\).*?(?=^function Snapshot)",
                          plan)[0]
    preparation = preparation.replace(snapshot, inventory + snapshot, 1)
    preparation = preparation.replace('$Stage,$L,"$Trial/hermes-home/outbox"', '$Stage,"$Trial/hermes-home"')
    preparation = preparation.replace('Snapshot before;', 'Snapshot before; $SnapshotReady = $true;')
    preparation = preparation.replace('rev-parse --short HEAD', 'rev-parse HEAD').replace("'e44bb06'", "$Commit")
    preparation = preparation.replace('Assert-Cognia; $Started', '$CanCheckCognia = $true; Assert-Cognia; $Started')
    preparation = re.sub(r'(?m)^& \$Py -B .*? prepare .*$', '& $Py -B "$BuilderDir/kb4.py" "$Trial/kb" > "$L/step1.log" 2>&1',
                         preparation)
    preparation = preparation.replace("| Set-Content -LiteralPath \"$L/meta.txt\"", '| Add-Content -LiteralPath "$L/meta.txt"')

    yaml = re.search(r"```yaml\n(.*?)```", plan, re.S)[1]
    yaml = yaml.replace("default: fake-step2", "default: " + alias)
    yaml = yaml.replace("context_length: 65536", f"context_length: {context}")
    yaml = yaml.replace("cli: [cognia]", "cli: [cognia, file]")
    if not fake:
        yaml = yaml.replace(", streaming: false", "")
    if effort:
        yaml = yaml.replace("agent: {", f"agent: {{reasoning_effort: {effort}, ")
    yaml = yaml.replace("command: '<COGNIA>/.venv/Scripts/python.exe'", "command: '<COGNIA_PY>'")
    if yaml.count("unmanaged_idle_exit_seconds: 10}") != 1:
        raise ValueError("expected the gateway idle limit in the trial settings")
    # The gateway must outlive the model time of a case; the job ends it with the run.
    yaml = yaml.replace("unmanaged_idle_exit_seconds: 10}", "unmanaged_idle_exit_seconds: 3600}")
    plain = yaml.split("mcp_discovery_timeout:", 1)[0].replace("cli: [cognia, file]", "cli: [file]")
    manifest = dict(cases=[case["id"] for case in cases], commit=commit,
                    profile=args.profile, threads=args.threads, questions=args.questions,
                    questions_sha256=hashlib.sha256(questions.encode("utf-8")).hexdigest(),
                    settings=dict(alias=alias, args=launch, model=Path(model).name if model else None,
                                  context=context, reasoning_effort=effort, memory_floor_bytes=memory_floor,
                                  case_limit_seconds=case_limit))
    stage = re.search(r"stage=r'''(.*?)'''", step12_builder, re.S)[1]
    variables = dict(Worktree=repo.as_posix(), BuilderDir=HERE.as_posix(), Commit=commit,
                     Alias=alias, ServerPath=str(server), ModelPath=str(model))
    constants = "\n".join(f"${key} = {ps_string(value)}" for key, value in variables.items())
    constants += "\n$Prior = @(" + ", ".join(ps_string(path) for path in prior) + ")"
    constants += "\n$ServerArgs = @(" + ", ".join(map(ps_string, launch)) + ")"
    constants += "\n$H5Extra = @(" + ", ".join(map(ps_string, H5_EXTRA)) + ")"
    constants += f"\n$MemoryFloor = [long]{memory_floor}\n$CaseLimit = {case_limit}\n$Fake = ${str(fake).lower()}\n$Pilot = ${str(is_pilot).lower()}"
    script = (HEADER + "\n" + constants + "\n" + JOB + FUNCTIONS + RUN_START
              + "\n" + preparation + stage + RUN_MODEL
              + f"\n$CogniaYaml = @'\n{yaml}'@\n$PlainYaml = @'\n{plain}'@\n"
              + RUN_CASES + RUN_END)
    output.mkdir(parents=True, exist_ok=True)
    root.mkdir()
    (root / "cases.json").write_text(json_text(cases) + "\n", "utf-8")
    (root / "run.json").write_text(json_text(manifest) + "\n", "utf-8")
    (root / "run4.ps1").write_text(script, "utf-8")
    print(root)
HEADER = r"""
#Requires -Version 7.4
param([string]$LiveHome = '')
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
Set-StrictMode -Version 3.0
$invocationArgs = [Environment]::GetCommandLineArgs()
$fileIndex = [Array]::IndexOf($invocationArgs, '-File')
if ($fileIndex -lt 0 -or $fileIndex + 1 -ge $invocationArgs.Length -or
    [IO.Path]::GetFullPath($invocationArgs[$fileIndex + 1]) -ne $PSCommandPath -or
    $MyInvocation.InvocationName -eq '.') {
    throw 'Start this script in a fresh pwsh -NoProfile -File process'
}
$L = "$PSScriptRoot/logs"
$Outbox = "$PSScriptRoot/outbox".Replace('\','/')
if ((Test-Path -LiteralPath $Outbox)) { throw 'Run outbox already exists' }
New-Item -ItemType Directory -Path $L | Out-Null
$RunToken = [guid]::NewGuid().ToString('N')
$StartUtc = [DateTimeOffset]::UtcNow
$Clock = [Diagnostics.Stopwatch]::StartNew()
$Status = 'ERROR'
$Detail = $null
$CleanupErrors = [Collections.Generic.List[string]]::new()
$MinCommit = $null
$LastMemoryMs = -1000
$LastConnectionsMs = -1000
$JobReady = $false
$Server = $null
$ServerStarted = $false
$SnapshotReady = $false
$CanCheckCognia = $false
$H1Stopped = $false
$Listening = @()
"""

JOB = r"""
$JobSource = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;

public static class TrialJob {
    [StructLayout(LayoutKind.Sequential)]
    struct Performance {
        public uint Size;
        public UIntPtr CommitTotal, CommitLimit, CommitPeak, PhysicalTotal, PhysicalAvailable,
            SystemCache, KernelTotal, KernelPaged, KernelNonpaged, PageSize;
        public uint Handles, Processes, Threads;
    }
    [DllImport("psapi.dll", SetLastError = true)]
    static extern bool GetPerformanceInfo(out Performance info, int size);
    [DllImport("kernel32.dll", EntryPoint = "CreateJobObjectW", SetLastError = true)]
    static extern IntPtr CreateJobObject(IntPtr attributes, IntPtr name);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(IntPtr job, int kind, IntPtr data, int size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool QueryInformationJobObject(IntPtr job, int kind, IntPtr data, int size, IntPtr written);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(int access, bool inherit, int pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool member);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool TerminateProcess(IntPtr process, uint code);
    [DllImport("kernel32.dll")]
    static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);

    // The dedicated PowerShell host joins before launching commands.
    // Children inherit membership. Host exit closes the kill-on-close handle.
    static IntPtr job;
    public static void Begin() {
        job = CreateJobObject(IntPtr.Zero, IntPtr.Zero);
        if (job == IntPtr.Zero) throw new Win32Exception();
        int size = IntPtr.Size == 8 ? 144 : 112; // JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        IntPtr data = Marshal.AllocHGlobal(size);
        try {
            Marshal.Copy(new byte[size], 0, data, size);
            Marshal.WriteInt32(data, 16, 0x2000); // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if (!SetInformationJobObject(job, 9, data, size) ||
                !AssignProcessToJobObject(job, GetCurrentProcess())) throw new Win32Exception();
        } catch {
            CloseHandle(job);
            throw;
        } finally {
            Marshal.FreeHGlobal(data);
        }
    }

    public static int[] Ids() {
        for (int capacity = 32; capacity <= 65536; capacity *= 2) {
            int size = 8 + IntPtr.Size * capacity;
            IntPtr data = Marshal.AllocHGlobal(size);
            try {
                if (!QueryInformationJobObject(job, 3, data, size, IntPtr.Zero)) {
                    int error = Marshal.GetLastWin32Error();
                    if (error == 234) continue; // ERROR_MORE_DATA
                    throw new Win32Exception(error);
                }
                int[] ids = new int[Marshal.ReadInt32(data, 4)];
                for (int i = 0; i < ids.Length; i++)
                    ids[i] = Marshal.ReadIntPtr(data, 8 + IntPtr.Size * i).ToInt32();
                return ids;
            } finally {
                Marshal.FreeHGlobal(data);
            }
        }
        throw new InvalidOperationException("Too many owned processes");
    }

    public static void Stop(int pid) {
        if (pid == Environment.ProcessId) return;
        IntPtr process = OpenProcess(0x101001, false, pid); // synchronize, query limited, terminate
        if (process == IntPtr.Zero) {
            int error = Marshal.GetLastWin32Error();
            if (error == 87) return; // Already exited.
            throw new Win32Exception(error);
        }
        try {
            // Check ownership on the very handle used to terminate.
            if (!IsProcessInJob(process, job, out bool member)) throw new Win32Exception();
            if (member && !TerminateProcess(process, 1)) {
                int error = Marshal.GetLastWin32Error();
                if (WaitForSingleObject(process, 0) != 0) throw new Win32Exception(error);
            }
        } finally {
            CloseHandle(process);
        }
    }

    public static long FreeCommit() {
        if (!GetPerformanceInfo(out Performance info, Marshal.SizeOf<Performance>())) throw new Win32Exception();
        return checked(((long)info.CommitLimit.ToUInt64() - (long)info.CommitTotal.ToUInt64())
                       * (long)info.PageSize.ToUInt64());
    }
}
'@
"""

FUNCTIONS = r"""
# Ends every process of this run except the given ones. A process that is already ending refuses the call,
# so only what is still there after ten seconds counts.
function Stop-Owned($keep) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $refused = ''
    do {
        $live = @([TrialJob]::Ids() | Where-Object { $_ -notin $keep })
        foreach ($id in $live) { try { [TrialJob]::Stop($id) } catch { $refused = $_.Exception.Message } }
        if ($live.Count) { Start-Sleep -Milliseconds 100 }
    } while ($live.Count -and $watch.Elapsed.TotalSeconds -lt 10)
    if ($live.Count) { throw "Processes of this run are still live: $($live -join ', ') $refused" }
}

# A process that starts or ends has no readable command line for a moment.
function Wait-HermesIdle {
    for ($try = 0; ; $try++) {
        try { Assert-HermesIdle | Out-Null; return } catch { if ($try -ge 10) { throw } }
        Start-Sleep -Seconds 1
    }
}

function Append-Json($Path, $Value) {
    $Value | ConvertTo-Json -Depth 8 -Compress | Add-Content -LiteralPath $Path -Encoding utf8
}

function Read-Memory($Phase) {
    if ($Clock.ElapsedMilliseconds - $script:LastMemoryMs -lt 1000) { return }
    $script:LastMemoryMs = $Clock.ElapsedMilliseconds
    $free = $null
    $memoryError = $null
    try { $free = [TrialJob]::FreeCommit() } catch { $memoryError = $_.Exception.Message }
    Append-Json "$L/memory.jsonl" ([ordered]@{
        time = [DateTimeOffset]::UtcNow.ToString('o'); phase = $Phase
        free_commit_bytes = $free; error = $memoryError
    })
    if ($null -eq $free) {
        $script:Status = 'STOP_MEMORY_UNREADABLE'
        throw "Free commit unavailable: $memoryError"
    }
    if ($null -eq $script:MinCommit -or $free -lt $script:MinCommit) { $script:MinCommit = $free }
    $floor = if ($Fake -and $Phase -eq 'before_server') { [Math]::Min($MemoryFloor, 4GB) } else { $MemoryFloor }
    if ($free -lt $floor) {
        $script:Status = 'STOP_LOW_MEMORY'
        throw "Free commit $free bytes below $floor bytes"
    }
}

function Sample-Connections {
    $at = [DateTimeOffset]::UtcNow.ToString('o')
    $before = @([TrialJob]::Ids() | Where-Object { $_ -ne $PID })
    $rows = & "$env:SystemRoot/System32/netstat.exe" -ano
    if ($LASTEXITCODE -ne 0) { throw 'Connection sample failed' }
    $after = [TrialJob]::Ids()
    $ids = @($before | Where-Object { $_ -in $after })
    $sample = @("$at PIDs $($ids -join ',')")
    $script:Listening = @()
    foreach ($row in $rows) {
        if ($row -match '^\s*(TCP|UDP)\s+(\S+)\s+(\S+)\s+.*?(\d+)\s*$' -and [int]$Matches[4] -in $ids) {
            if ($Matches[1] -eq 'TCP' -and $Matches[3] -in '0.0.0.0:0','[::]:0','*:*') {
                $script:Listening += $Matches[2]
                $row = "TCP $($Matches[2]) $($Matches[3]) LISTENING $($Matches[4])"
            }
            $sample += $row
        }
    }
    Add-Content -LiteralPath "$L/connections.txt" -Value $sample
    $script:LastConnectionsMs = $Clock.ElapsedMilliseconds
}

function Sample($Phase) {
    Read-Memory $Phase
    if ($Clock.ElapsedMilliseconds - $script:LastConnectionsMs -ge 1000) { Sample-Connections }
}

function Assert-Server {
    if ($Server.HasExited) { throw "Server exited ($($Server.ExitCode)); inspect server logs" }
}

function Start-Logged($Exe, [string[]]$Words, $Stdout, $Stderr) {
    # Windows argv quoting for paths, Unicode prompts and embedded quotes.
    $arguments = foreach ($word in $Words) {
        '"' + ($word -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
    }
    $launch = @{
        FilePath = $Exe; ArgumentList = ($arguments -join ' '); WorkingDirectory = "$Trial/work"
        WindowStyle = 'Hidden'; PassThru = $true; RedirectStandardOutput = $Stdout; RedirectStandardError = $Stderr
    }
    $process = Start-Process @launch
    $null = $process.Handle
    $process
}

function Server-Offset {
    if (Test-Path -LiteralPath "$L/server.log" -PathType Leaf) { return (Get-Item -LiteralPath "$L/server.log").Length }
    return 0
}

function Read-H1($Label) {
    $words = @('-I','-B',"$BuilderDir/../step4/score.py",'--h1-stop') + $Prior + @($PSScriptRoot)
    $stdout = "$L/$Label-h1.txt"
    $process = Start-Logged $Py $words $stdout "$L/$Label-h1.stderr"
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (!$process.WaitForExit(200)) {
        if ($ServerStarted) { Sample 'h1'; Assert-Server }
        if ($timer.Elapsed.TotalSeconds -ge 30) { throw 'H1 scorer timed out' }
    }
    $decision = Get-Content -LiteralPath $stdout -Raw
    if ($process.ExitCode -ne 0 -or $null -eq $decision -or $decision.Trim() -cnotin 'STOP','CONTINUE') {
        throw "H1 scorer failed for $Label; inspect the H1 logs"
    }
    if ($decision.Trim() -ceq 'STOP') { $script:H1Stopped = $true }
}
"""

RUN_START = r"""
try {
    Copy-Item -LiteralPath "$PSScriptRoot/run.json" -Destination "$L/run.json"
    New-Item -ItemType Directory -Path $Outbox | Out-Null
    New-Item -ItemType File -Path "$L/case-results.jsonl" | Out-Null
    "Run start $($StartUtc.ToString('o'))" | Set-Content -LiteralPath "$L/meta.txt"
    Add-Type -TypeDefinition $JobSource
    [TrialJob]::Begin()
    $JobReady = $true
"""

RUN_MODEL = r"""
if ($Prior.Count) { Read-H1 'prior' }
$env:COGNIA_SERVICE_CONFIG = "$Trial/kb/service.toml"
& $Py -B "$BuilderDir/build4.py" --tool-list-bytes $Py "$Trial/kb/service" > "$L/tool-list-bytes.txt" 2> "$L/tool-list.stderr"
if ($LASTEXITCODE -ne 0 -or (Get-Content -LiteralPath "$L/tool-list-bytes.txt" -Raw) -notmatch '^\s*[1-9]\d*\s*$') {
    throw 'Could not measure the served Cognia tool list'
}
Remove-Item Env:COGNIA_SERVICE_CONFIG
$env:LOCALAPPDATA = "$Trial/account"
$env:PYTHONPATH = $Stage
$env:HERMES_WRITE_SAFE_ROOT = $Outbox
& $HermesPy -B -c 'import importlib.util as u, importlib.metadata as m, os, pathlib; assert pathlib.Path(u.find_spec("hermes_cli").origin).resolve().parent.parent == pathlib.Path(os.environ["HERMES_INSTALL_ROOT"]).resolve(); assert m.version("mcp") == "2.3.0"' > "$L/runtime-check.txt" 2>&1
if ($LASTEXITCODE -ne 0) { throw 'Staged import or SDK check failed' }
# The copy has no bytecode and -B never writes any: each start would compile it anew and can miss Hermes' 60 s start limit.
& $HermesPy -B -m compileall -q -j 8 -x '[\\/](tests|node_modules)[\\/]' $Stage > "$L/compile.txt" 2>&1
"Compile exit $LASTEXITCODE; seconds $($Clock.Elapsed.TotalSeconds) since run start" | Add-Content -LiteralPath "$L/meta.txt"

$Port = 0
if (!$Fake) {
    $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $probe.Start()
    try { $Port = $probe.LocalEndpoint.Port } finally { $probe.Stop() }
}
Read-Memory 'before_server'
$ServerClock = [Diagnostics.Stopwatch]::StartNew()
if ($Fake) {
    $Server = Start-Logged $Py @('-I','-B',"$BuilderDir/build4.py",'--fake-server',"$L/ready.json","$L/server.log",'1500') "$L/server.stdout" "$L/server.stderr"
} else {
    $arguments = @('-m',$ModelPath,'--alias',$Alias,'--host','127.0.0.1','--port',[string]$Port) + $ServerArgs
    $Server = Start-Logged $ServerPath $arguments "$L/server.stdout" "$L/server.log"
}
$ServerStarted = $true
$Ready = $false
$ReadyLimit = if ($Fake) { 15 } else { 180 }
while ($ServerClock.Elapsed.TotalSeconds -lt $ReadyLimit) {
    Sample 'startup'
    Assert-Server
    if ($Fake -and (Test-Path -LiteralPath "$L/ready.json" -PathType Leaf)) {
        $info = Get-Content -LiteralPath "$L/ready.json" -Raw | ConvertFrom-Json
        $Port = [int]$info.port
        if ($Port -lt 1 -or $Port -gt 65535 -or $info.pid -notin [TrialJob]::Ids()) { throw 'Invalid fake readiness' }
    }
    if ($Port -gt 0 -and "127.0.0.1:${Port}" -in $Listening) {
        if ($Fake) { $Ready = $true } else {
            try {
                $health = Invoke-RestMethod "http://127.0.0.1:${Port}/health" -TimeoutSec 1 -NoProxy
                $Ready = $health.status -eq 'ok'
            } catch {}
        }
        if ($Ready) { break }
    }
    Start-Sleep -Milliseconds 200
}
if (!$Ready) { throw "Server readiness timed out after $ReadyLimit s" }
while ($Clock.ElapsedMilliseconds - $LastMemoryMs -lt 1000) {
    Assert-Server
    Start-Sleep -Milliseconds 50
}
Sample 'ready'
Assert-Server
$ServerIds = @([TrialJob]::Ids())  # this host, the server and its children: everything that outlives a case
"Server ready after $($ServerClock.Elapsed.TotalSeconds) s" | Add-Content -LiteralPath "$L/meta.txt"
"""

RUN_CASES = r"""
New-Item -ItemType Directory -Path "$Trial/home-plain" | Out-Null
foreach ($caseHome in 'hermes-home','home-plain') {
    $yaml = if ($caseHome -eq 'hermes-home') { $CogniaYaml } else { $PlainYaml }
    $yaml = $yaml.Replace('<PORT>',[string]$Port).Replace('<TRIAL>',$Trial.Replace("'","''"))
    $yaml = $yaml.Replace('<COGNIA>',$Cognia.Replace("'","''")).Replace('<COGNIA_PY>',$Py.Replace("'","''"))
    [IO.File]::WriteAllText("$Trial/$caseHome/config.yaml", $yaml)
}


$CallRow = $null
# Sets $CallRow to the result row. The first call in a home also starts its gateway, which stays for the later calls.
function Invoke-Hermes($case, $limit, $log) {
    $env:HERMES_HOME = "$Trial/$($case.home)"
    New-Item -ItemType Directory -Path "$Outbox/$($case.id)" | Out-Null
    $row = [ordered]@{ id = $case.id; status = 'ABORTED'; server_log_start = (Server-Offset) }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    try {
        $words = @('-B','-m','hermes_cli.main','chat','--oneshot','-Q','--format','stream-json',
            '--toolsets',$case.tools,'--ignore-rules','--model',$Alias,'--provider','custom',
            '--base-url',"http://127.0.0.1:${Port}/v1",'--api-key','trial-fake-key',
            '-q',$case.q.Replace('<OUTBOX>',$Outbox))
        $cli = Start-Logged $HermesPy $words "$L/$($case.id).jsonl" "$L/$($case.id).stderr"
        while (!$cli.WaitForExit(200)) {
            Sample 'case'
            Assert-Server
            if ($timer.Elapsed.TotalSeconds -ge $limit) {
                $row.status = 'TIMEOUT'
                # The CLI is a launcher: its worker, the gateway and the Cognia server must end with it.
                Stop-Owned $ServerIds
                break
            }
        }
        if ($row.status -ne 'TIMEOUT') {
            $row.status = 'EXIT'
            $row.exit_code = $cli.ExitCode
        }
    } finally {
        $row.seconds = $timer.Elapsed.TotalSeconds
        $row.server_log_end = Server-Offset
        Append-Json $log $row
    }
    $script:CallRow = $row
}

$Timeouts = 0
$RunCases = Get-Content -LiteralPath "$PSScriptRoot/cases.json" -Raw | ConvertFrom-Json
$Warm = @()
foreach ($case in $RunCases) {
    if ($H1Stopped -and $case.id.StartsWith('Q') -and $case.id -notin $H5Extra) {
        Append-Json "$L/case-results.jsonl" ([ordered]@{ id = $case.id; status = 'SKIPPED_H1' })
        continue
    }
    Sample 'between_cases'
    Assert-Server
    if ($case.home -notin $Warm) {
        $call = [pscustomobject]@{ id = "warmup-$($case.id)"; home = $case.home; tools = $case.tools; q = 'Reply with the word ready.' }
        foreach ($try in 1, 2) {
            $call.id = "warmup-$($case.id)-$try"
            Invoke-Hermes $call 420 "$L/warmup.jsonl"
            if ($CallRow.status -eq 'EXIT' -and $CallRow.exit_code -eq 0) { break }
        }
        if ($CallRow.status -ne 'EXIT' -or $CallRow.exit_code -ne 0) { throw "Warm-up before $($case.id) failed twice" }
        $Warm += $case.home
    }
    Invoke-Hermes $case $CaseLimit "$L/case-results.jsonl"
    $CaseLimit = 420
    if ($CallRow.status -eq 'TIMEOUT') { $Timeouts++; $Warm = @() }  # the gateways ended too

    if ($Pilot -and $Timeouts -ge 2) {
        $Status = 'STOP_PILOT_TIMEOUTS'
        $Detail = 'Pilot reached its second case timeout'
        break
    }
    Assert-Server
    if ($case.id.StartsWith('Q')) { Read-H1 $case.id }
}
if ($Status -eq 'ERROR') {
    Sample 'end_cases'
    Assert-Server
    $Status = 'NATURAL_EXIT'
}
"""

RUN_END = r"""
} catch {
    $Detail = "$($_.Exception.Message) @ script line $($_.InvocationInfo.ScriptLineNumber)"
} finally {
    if ($JobReady) {
        try { if ($ServerStarted) { Sample-Connections } } catch { $CleanupErrors.Add($_.Exception.Message) }
        try {
            Stop-Owned @($PID)
        } catch {
            $CleanupErrors.Add($_.Exception.Message)
            $Status = 'LEFTOVERS'
        }
        try { if ($ServerStarted) { Sample-Connections } } catch { $CleanupErrors.Add($_.Exception.Message) }
        if ($ServerStarted -and $Status -eq 'NATURAL_EXIT') {
            try { Read-Memory 'cleanup' } catch {
                if ($Status -eq 'NATURAL_EXIT') { $Status = 'ERROR' }
                $Detail = $_.Exception.Message
            }
        }
    }
    if ($CanCheckCognia) {
        try { Assert-Cognia } catch { $CleanupErrors.Add($_.Exception.Message) }
    }
    if ($SnapshotReady) {
        try {
            Snapshot after
            foreach ($key in $Inventory.Keys) {
                if ((Get-FileHash "$L/$key-before.csv").Hash -ne (Get-FileHash "$L/$key-after.csv").Hash) {
                    $CleanupErrors.Add("Live Hermes metadata changed ($key)")
                }
            }
        } catch { $CleanupErrors.Add($_.Exception.Message) }
    }
    if ($CleanupErrors.Count -and $Status -eq 'NATURAL_EXIT') { $Status = 'ERROR' }
    $EndUtc = [DateTimeOffset]::UtcNow
    [ordered]@{
        status = $Status; detail = $Detail; min_free_commit_bytes = $MinCommit
        started_at = $StartUtc.ToString('o'); ended_at = $EndUtc.ToString('o')
        seconds = $Clock.Elapsed.TotalSeconds; cleanup_errors = @($CleanupErrors.ToArray())
    } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath "$L/result.json" -Encoding utf8
    Write-Output "RESULT $Status"
}
if ($Status -eq 'NATURAL_EXIT') { exit 0 }
exit 1
"""


def main():
    if sys.argv[1:2] == ["--fake-server"]:
        return fake_server(sys.argv[2:])
    if sys.argv[1:2] == ["--tool-list-bytes"]:
        return tool_list_bytes(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("profile")
    parser.add_argument("threads", type=positive)
    parser.add_argument("cases", help="pilot, rest, all or comma-separated case IDs")
    parser.add_argument("worktree", type=Path, nargs="?", default=COGNIA)
    parser.add_argument("--run-name")
    parser.add_argument("--questions", default="questions.json", help="question file in step4")
    parser.add_argument("--output-dir", type=Path, default=ARCHIVE, help="parent of the named run folder")
    parser.add_argument("--prior-run", type=Path, action="append", default=[], help="earlier run for H1, repeatable")
    parser.add_argument("--fake-case-seconds", type=positive, help="time limit of the first case only")
    parser.add_argument("--fake-min-free-commit-bytes", type=positive)
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
