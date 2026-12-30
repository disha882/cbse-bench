Get-CimInstance Win32_Process |
  Where-Object { $_.Name -match 'python|node|streamlit' } |
  Select-Object ProcessId,Name,CommandLine |
  Format-List
