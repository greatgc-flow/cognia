import re,subprocess,pathlib
W=pathlib.Path('{{WORKSPACE}}'); T=W/'_pkg/plan/hermes-trial/STEP12.md'
t=T.read_text(encoding='utf-8')
ps=re.findall(r'```powershell\n(.*?)```',t,re.S); ym=re.findall(r'```yaml\n(.*?)```',t,re.S)
assert (len(ps),len(ym))==(3,1)
head=subprocess.run(['git','-C',str(W/'cognia'),'rev-parse','--short','HEAD'],capture_output=True,text=True).stdout.strip()
def sub(s,a,b):
    assert s.count(a)==1,(a,s.count(a)); return s.replace(a,b)
a=ps[0]
a=sub(a,'<OWNER-CONFIRMED ABSOLUTE LIVE HOME>','{{WORKSPACE}}/AI_Agent/hermes')
a=sub(a,'<OPERATOR-SUPPLIED ABSOLUTE HERMES INTERPRETER>','{{WORKSPACE}}/AI_Agent/hermes/installs/6a6f553262793f6e/environments/8a17329a8b77424fbc08ce3058c606f0/venv/Scripts/python.exe')
a=sub(a,"-ne 'e44bb06'","-ne '%s'"%head)
# same fields as the planned Metadata/Snapshot, read through .NET (284k entries in seconds)
a=re.sub(r'(?m)^function Snapshot\(.*$',lambda m:r'''function Snapshot($When) { foreach ($label in $Inventory.Keys) { $root = $Inventory[$label]; if (!(Test-Path -LiteralPath $root -PathType Container)) { throw "Snapshot root unavailable ($When): $root" }
  $rows=[Collections.Generic.List[string]]::new(); $stack=[Collections.Generic.Stack[IO.DirectoryInfo]]::new(); $top=[IO.DirectoryInfo]$root; $rows.Add("$($top.FullName)|dir|$($top.LastWriteTimeUtc.Ticks)|$([int]$top.Attributes)"); $stack.Push($top)
  $opt=[IO.EnumerationOptions]::new(); $opt.AttributesToSkip=0; $opt.IgnoreInaccessible=$false
  while ($stack.Count) { foreach ($e in $stack.Pop().EnumerateFileSystemInfos('*',$opt)) { $dir=$e -is [IO.DirectoryInfo]; $rows.Add("$($e.FullName)|$($dir ? 'dir' : $e.Length)|$($e.LastWriteTimeUtc.Ticks)|$([int]$e.Attributes)"); if ($dir -and !($e.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $stack.Push($e) } } }
  $rows.Sort([StringComparer]::Ordinal); [IO.File]::WriteAllLines("$L/$label-$When.csv",$rows); "Snapshot $When $label entries $($rows.Count)" | Add-Content -LiteralPath "$L/meta.txt" } }''',a,count=1)
assert 'EnumerateFileSystemInfos' in a
a=sub(a,'| Set-Content -LiteralPath "$L/meta.txt"','| Add-Content -LiteralPath "$L/meta.txt"')
stage=r'''
$bad=@(Get-ChildItem -LiteralPath $Stage -Recurse -Force | Where-Object { ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $_.Name -in '.git','.env','.venv','venv','node_modules','__pycache__','install-stamp.json' })
if ($bad) { $bad | Select-Object -First 12 FullName; throw 'Excluded or reparse entry in the stage' }
'''
y=ym[0].replace("'","'")
yaml="\n$Yaml=@'\n"+y+"'@\n$Yaml=$Yaml.Replace('<PORT>',[string]$Port).Replace('<TRIAL>',$Trial).Replace('<COGNIA>',$Cognia); [IO.File]::WriteAllText(\"$Trial/hermes-home/config.yaml\",$Yaml)\n"
end=r'''
  $Result = if ($Cli.HasExited -and $Fake.HasExited -and $Owned.Count -eq 0) { 'NATURAL_EXIT' } else { 'TIMEOUT' }
} catch { $Result = "ERROR: $($_.Exception.Message) @ $($_.InvocationInfo.ScriptLineNumber)" }
finally {
  try {
    if ($Fake) {
      Sample
      foreach ($o in @($Owned | Sort-Object CreationDate -Descending)) { $now=Get-CimInstance Win32_Process -Filter "ProcessId=$($o.ProcessId)"; if ($now -and [Math]::Abs(($now.CreationDate-$o.CreationDate).TotalMilliseconds) -lt 1 -and (("$($now.ExecutablePath)".Replace('\','/').StartsWith("$Install/",[StringComparison]::OrdinalIgnoreCase)) -or ("$($now.CommandLine)".Replace('\','/') -match ([regex]::Escape($Trial)+"|"+[regex]::Escape($FakeScript)+"|cognia\.cli\.main")))) { "stopped $($o.ProcessId) $($o.Name)"; Stop-Process -Id $o.ProcessId -Force } }
      Start-Sleep -Milliseconds 500; Sample; "survivors $($Owned.Count)"
    }
    "cli exit $($Cli.ExitCode); fake exit $($Fake.ExitCode); run seconds $($Clock.Elapsed.TotalSeconds)" | Tee-Object -FilePath "$L/meta.txt" -Append
    Assert-Cognia
    if ($L -and (Test-Path "$L")) { Snapshot after; foreach ($k in $Inventory.Keys) { $same=(Get-FileHash "$L/$k-before.csv").Hash -eq (Get-FileHash "$L/$k-after.csv").Hash; "metadata $k same: $same"; if (!$same) { Compare-Object (Get-Content "$L/$k-before.csv") (Get-Content "$L/$k-after.csv") | Select-Object -First 12 | ForEach-Object { "$($_.SideIndicator) $($_.InputObject)" } } } }
  } catch { "TEARDOWN ERROR: $($_.Exception.Message)" }
  "RESULT $Result"
}
'''
out='$Fake=$null; $Cli=$null; $Clock=$null; $Owned=@()\ntry {\n'+a+stage+ps[1]+yaml+ps[2]+end
(pathlib.Path('{{PACKAGE}}/private/hermes-trial-1227') / 'run.ps1').write_text(out,encoding='utf-8')
print(head,len(out))
