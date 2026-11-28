$s = (Get-ScheduledTask -TaskName "jobfinder-jobstreet").Settings
$s.WakeToRun = $true
$s.DisallowStartIfOnBatteries = $false
$s.StopIfGoingOnBatteries = $false
Set-ScheduledTask -TaskName "jobfinder-jobstreet" -Settings $s
