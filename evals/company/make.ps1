# Lets an installed copy of Word save the synthetic company documents, so that they are real Word files.
# Run on Windows: powershell -File make.ps1 <folder with the files of company_documents.py> <folder for the result> [-Pdf]
param([string]$from, [string]$to, [switch]$Pdf)
$ErrorActionPreference = 'Stop'
$from = (Resolve-Path $from).Path; $to = (Resolve-Path $to).Path
$before = @(Get-Process WINWORD -ErrorAction SilentlyContinue).Id
$word = New-Object -ComObject Word.Application
$mine = @(Get-Process WINWORD -ErrorAction SilentlyContinue).Id | Where-Object { $before -notcontains $_ }
$word.Visible = $false
$word.DisplayAlerts = 0
try {
  foreach ($file in Get-ChildItem $from -Filter *.docx) {
    $doc = $word.Documents.Open($file.FullName, $false, $true)
    $doc.TablesOfContents.Item(1).Update()
    $doc.RemoveDocumentInformation(99)  # No personal name may be in the file.
    $path = Join-Path $to $file.Name
    $doc.SaveAs2([ref][string]$path, [ref]16)
    if ($Pdf) { $doc.ExportAsFixedFormat([IO.Path]::ChangeExtension($path, 'pdf'), 17) }
    "$($file.Name): $($doc.ComputeStatistics(2)) pages, $($doc.ComputeStatistics(0)) words"
    $doc.Close([ref]0)
  }
} catch { "FAILED: $_ at $($_.InvocationInfo.ScriptLineNumber)" } finally { $word.Quit([ref]0); [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word) }
$word = $null; [GC]::Collect(); [GC]::WaitForPendingFinalizers(); Start-Sleep -Milliseconds 1500
foreach ($id in $mine) { if (Get-Process -Id $id -ErrorAction SilentlyContinue) { Stop-Process -Id $id -Confirm:$false } }
