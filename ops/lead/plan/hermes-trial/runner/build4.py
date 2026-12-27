"""Write run4.ps1 and cases.json (into the private run folder) for trial step 4: build4.py PROFILE THREADS CASE_IDS|all [COGNIA_WORKTREE]"""
import sys, json, re, datetime, pathlib
prof, threads, wanted = sys.argv[1:4]; repo = sys.argv[4] if len(sys.argv) > 4 else None; here = pathlib.Path(__file__).parent; W = pathlib.Path('{{WORKSPACE}}'); out_dir = W / '_pkg/private/hermes-trial-1227'; out_dir.mkdir(parents=True, exist_ok=True)
code = (here / 'build.py').read_text(encoding='utf-8').split("stage=r'''")[0]
g = {'__file__': str(here / 'build.py')}; exec(code, g); a, ps, sub = g['a'], g['ps'], g['sub']
kit = W / 'AI_Agent/localai'; p = json.loads((kit / 'llm-profiles.json').read_text(encoding='utf-8'))[prof]; port = 9941
args = p['args']; args = args[:args.index('-t') + 1] + [threads] + args[args.index('-t') + 2:]
srv = ' '.join(f'"{x}"' if ' ' in x or '/' in x else x for x in ['-m', str(kit / p['model']).replace('\\', '/'), '--alias', p['alias'], '--host', '127.0.0.1', '--port', str(port)] + args)
# --- cases
q = json.loads((W / '_pkg/plan/hermes-trial/step4/questions.json').read_text(encoding='utf-8')); cases = []
for c in q['answerable'] + q['unanswerable']: cases.append(dict(id=c['id'], home='hermes-home', tools='cognia', q=q['rule'] + ' QUESTION: ' + c['ask']))
for c in q['notes']: cases.append(dict(id=c['id'], home='hermes-home', tools='cognia,file', q=q['note_rule'].replace('{outbox}', '<OUTBOX>/' + c['id']).replace('{id}', c['id']).replace('{date}', datetime.date.today().isoformat()) + ' TASK: ' + c['ask']))
for c in q['answerable'][::4]: cases.append(dict(id=c['id'].replace('Q', 'B'), home='home-plain', tools='file', q=q['rule_without_base'] + ' QUESTION: ' + c['ask']))
if wanted != 'all': cases = [c for c in cases if c['id'] in wanted.split(',')]
assert cases and not any('"' in c['q'] or c['q'].endswith('\\') for c in cases)
(out_dir / 'cases.json').write_text(json.dumps(cases, ensure_ascii=False), encoding='utf-8')
# --- preparation as in steps 1 and 2, with the readable base
line = next(l for l in a.splitlines() if l.startswith('& $Py -B "$Cognia/ops/lead/tools/bench/kb_scale.py" prepare'))
a = sub(a, line, f'& $Py -B "{here.as_posix()}/kb4.py" "$Trial/kb" > "$L/step1.log" 2>&1')
b = ps[1]
i = b.index('& $FakePy -I -B $FakeScript --self-check'); j = b.index('$Born = Get-Date'); b = b[:i] + b[j:]
i = b.index('$Fake = Start-Process'); j = b.index('$Birth[[int]$Fake.Id]'); b = b[:i] + f"""$Server = Start-Process '{str(kit / p['server']).replace(chr(92), '/')}' -ArgumentList '{srv}' -WorkingDirectory "$Trial/work" -WindowStyle Hidden -PassThru -RedirectStandardOutput "$L/server.stdout" -RedirectStandardError "$L/server.log"
""" + b[j:].replace('$Fake.', '$Server.')
b = b[:b.index('$ReadyFile = ')]
b += f"""
for ($i=0; $i -lt 180; $i++) {{ if ($Server.HasExited) {{ throw 'Model server exited; see server.log' }}; try {{ if ((Invoke-RestMethod 'http://127.0.0.1:{port}/health' -TimeoutSec 2 -NoProxy).status -eq 'ok') {{ break }} }} catch {{}}; Start-Sleep 1 }}
if ($i -ge 180) {{ throw 'Model server not ready in 180 s' }}; "server ready after $(((Get-Date)-$Born).TotalSeconds) s" | Tee-Object -FilePath "$L/meta.txt" -Append; Sample
"""
y = g['ym'][0]
y = sub(y, 'default: fake-step2', 'default: ' + p['alias']); y = sub(y, ', streaming: false}', '}'); y = sub(y, '<PORT>', str(port)); y = sub(y, 'cli: [cognia]', 'cli: [cognia, file]')
y = sub(y, 'unmanaged_idle_exit_seconds: 10}', 'unmanaged_idle_exit_seconds: 40}')
if p['efforts']: y = sub(y, 'agent: {', 'agent: {reasoning_effort: low, ')
plain = sub(y[:y.index('mcp_discovery_timeout')], 'cli: [cognia, file]', 'cli: [file]')
b += "\nNew-Item -ItemType Directory -Path \"$Trial/home-plain\" | Out-Null\n" + ''.join(f"$Yaml=@'\n{t}'@\n[IO.File]::WriteAllText(\"$Trial/{h}/config.yaml\",$Yaml.Replace('<TRIAL>',$Trial).Replace('<COGNIA>',$Cognia))\n" for h, t in (('hermes-home', y), ('home-plain', plain)))
b += r"""
$Clock=[Diagnostics.Stopwatch]::StartNew(); $Calls=[ordered]@{}; $Outbox="$Trial/hermes-home/outbox"; $env:HERMES_WRITE_SAFE_ROOT=$Outbox; Assert-HermesIdle
foreach ($c in (Get-Content -LiteralPath '<HERE>/cases.json' -Raw | ConvertFrom-Json)) {
  $env:HERMES_HOME="$Trial/$($c.home)"; New-Item -ItemType Directory -Path "$Outbox/$($c.id)" | Out-Null; $t=[Diagnostics.Stopwatch]::StartNew()
  $Cli = Start-Process $HermesPy -ArgumentList ('-B -m hermes_cli.main chat --oneshot -Q --format stream-json --toolsets {0} --ignore-rules --model <ALIAS> --provider custom --base-url http://127.0.0.1:<PORT>/v1 --api-key trial-fake-key -q "{1}"' -f $c.tools,$c.q.Replace('<OUTBOX>',$Outbox)) -WorkingDirectory "$Trial/work" -WindowStyle Hidden -PassThru -RedirectStandardOutput "$L/$($c.id).jsonl" -RedirectStandardError "$L/$($c.id).stderr"
  $null=$Cli.Handle; $Birth[[int]$Cli.Id]=$Cli.StartTime
  do { Sample } while (!$Cli.WaitForExit(700) -and !$Server.HasExited -and $t.Elapsed.TotalSeconds -lt 420)
  $how = if ($Cli.HasExited) { "exit $($Cli.ExitCode)" } else { $Cli.Kill(); 'TIMEOUT' }; $Calls[$c.id]=$t.Elapsed.TotalSeconds
  "case $($c.id) $how $([int]$t.Elapsed.TotalSeconds) s" | Tee-Object -FilePath "$L/meta.txt" -Append; $Calls | ConvertTo-Json | Set-Content -LiteralPath "$L/calls.json"
  if ($Server.HasExited) { throw 'Model server ended during the run' }
}
$Server.Kill(); $Server.WaitForExit(15000) | Out-Null
for ($i=0; $i -lt 70; $i++) { Sample; if ($Owned.Count -eq 0) { break }; Start-Sleep 1 }
$Result = if ($Owned.Count) { 'LEFTOVERS' } else { 'NATURAL_EXIT' }
""".replace('<ALIAS>', p['alias']).replace('<PORT>', str(port)).replace('<HERE>', out_dir.as_posix())
whole = (here / 'build.py').read_text(encoding='utf-8'); stage = re.search(r"stage=r'''(.*?)'''", whole, re.S)[1]; end = re.search(r"end=r'''(.*?)'''", whole, re.S)[1]
end = end[end.index('} catch {'):]; end = sub(end, '    if ($Fake) {', "    if ($Server -and !$Server.HasExited) { $Server.Kill(); $Server.WaitForExit(15000) | Out-Null; 'server stopped' }\n    if ($Server) {")
end = sub(end, 'cli exit $($Cli.ExitCode); fake exit $($Fake.ExitCode); run seconds', 'last cli exit $($Cli.ExitCode); run seconds'); end = sub(end, '+"|"+[regex]::Escape($FakeScript)+"|cognia', '+"|cognia')
mask = '' if int(threads) > 4 else f"[Diagnostics.Process]::GetCurrentProcess().ProcessorAffinity=[IntPtr]{((1 << int(threads)) - 1) << 2}\n"
out = "$ErrorActionPreference='Stop'; $Server=$null; $Cli=$null; $Clock=$null; $Owned=@()\n" + mask + 'try {\n' + a + stage + b + end
if repo:  # a lane's code under test, run by the clone's interpreter
    import subprocess
    git = lambda d: subprocess.run(['git', '-C', d, 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    clone = '{{REPOSITORY}}'
    out = sub(out, f"$Cognia = '{clone}'; $Py = \"$Cognia/", f"$Cognia = '{repo}'; $Py = \"{clone}/"); out = sub(out, f"-ne '{git(clone)}'", f"-ne '{git(repo)}'"); out = sub(out, "command: '<COGNIA>/.venv/", f"command: '{clone}/.venv/")
(out_dir / 'run4.ps1').write_text(out, encoding='utf-8'); print(prof, threads, [c['id'] for c in cases], len(out))
