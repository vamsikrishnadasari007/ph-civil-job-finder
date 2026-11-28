$dir = "C:\Users\dasari\Documents\Programs\webscrape\jobfinder"
schtasks.exe /Create /TN "jobfinder-jobstreet" /TR "$dir\run_jobstreet.bat" /SC HOURLY /MO 3 /F
$s = (Get-ScheduledTask -TaskName "jobfinder-jobstreet").Settings
$s.WakeToRun = $true
$s.StartWhenAvailable = $true
$s.ExecutionTimeLimit = "PT30M"
$s.MultipleInstances = "IgnoreNew"
Set-ScheduledTask -TaskName "jobfinder-jobstreet" -Settings $s
