# Makes the .docx files in this folder with an installed copy of Word, and saves what Word itself says
# their paragraphs are. Run on Windows: powershell -File make.ps1 <folder>. Afterwards check that no
# personal name is in the files. The text is invented.
param([string]$out)
$ErrorActionPreference = 'Stop'
$before = @(Get-Process WINWORD -ErrorAction SilentlyContinue).Id
$word = New-Object -ComObject Word.Application
$mine = @(Get-Process WINWORD -ErrorAction SilentlyContinue).Id | Where-Object { $before -notcontains $_ }
"Word before: $($before -join ','); started: $($mine -join ',')"
$word.Visible = $false
$word.DisplayAlerts = 0
function Add-Text($doc, $text, $style) {
  $doc.Content.InsertParagraphAfter()
  $p = $doc.Paragraphs.Item($doc.Paragraphs.Count - 1)
  $p.Range.InsertBefore($text)
  $p.Range.Style = $doc.Styles.Item([int]$style)
  return $p
}
function New-Policy($version) {
  $doc = $word.Documents.Add()
  $days = if ($version -eq 1) { '30' } else { '365' }
  [void](Add-Text $doc 'Data Retention Policy' -63)
  [void](Add-Text $doc 'Contents go here' -1)
  $h1 = Add-Text $doc 'Purpose' -2
  [void](Add-Text $doc 'This policy explains how long Example Company keeps personal data.' -1)
  [void](Add-Text $doc 'Customer data' -2)
  $keep = Add-Text $doc "We keep customer records for $days days after an account is closed." -1
  [void](Add-Text $doc 'Staff must follow these steps:' -1)
  [void](Add-Text $doc 'Confirm the request with the customer.' -49)
  [void](Add-Text $doc 'Delete the records from every system.' -49)
  if ($version -eq 2) { [void](Add-Text $doc 'Delete the backup copies too.' -49) }
  [void](Add-Text $doc 'Legal holds' -3)
  $break = Add-Text $doc 'BREAKMARK' -1
  $break.Range.Find.Execute('BREAKMARK', $false, $false, $false, $false, $false, $true, 0, $false, "Contact:^lLegal department^ttel. 555 0100", 1) | Out-Null
  [void](Add-Text $doc 'Schedule' -2)
  $t = Add-Text $doc 'TABLE' -1
  $r = $t.Range; $r.MoveEnd(1, -1) | Out-Null; $r.Text = ''
  $table = $doc.Tables.Add($r, 4, 3)
  $cells = @(@('ID','Data','Rule'), @('RET-001','Invoices','Invoices must be kept for 7 years.'), @('RET-002','Access logs',"Access logs must be kept for $(if ($version -eq 1) {'90'} else {'60'}) days."), @('RET-003','Backups','Backups must be encrypted.'))
  for ($i = 0; $i -lt 4; $i++) { for ($j = 0; $j -lt 3; $j++) { $table.Cell($i+1, $j+1).Range.Text = $cells[$i][$j] } }
  $table.Rows.Item(1).HeadingFormat = -1
  $table.Cell(4,3).Range.InsertParagraphAfter()
  $table.Cell(4,3).Range.Paragraphs.Item(2).Range.InsertBefore('Keys must be stored separately.')
  [void](Add-Text $doc 'Exceptions' -2)
  $last = Add-Text $doc 'The privacy officer may approve an exception in writing.' -1
  $mark = $keep.Range; $mark.Collapse(0); [void]$mark.Move(1, -1)
  $note = $doc.Footnotes.Add($mark)
  $note.Range.Text = 'Counted from the day the account is closed.'
  $box = $doc.Shapes.AddTextbox(1, 300, 300, 150, 50)
  $box.TextFrame.TextRange.Text = 'Questions? Ask the privacy office.'
  $doc.Sections.Item(1).Headers.Item(1).Range.Text = "Version $version"
  # Headings that Word numbers by itself, and a real table of contents.
  $list = $word.ListGalleries.Item(3).ListTemplates.Item(1)
  $toc = $doc.Paragraphs.Item(2).Range; $toc.MoveEnd(1, -1) | Out-Null; $toc.Text = ''
  [void]$doc.TablesOfContents.Add($toc)
  $doc.TablesOfContents.Item(1).Update()
  return $doc
}
function Save-Policy($doc, $name) {
  if ($doc.Revisions.Count -eq 0) { $doc.RemoveDocumentInformation(99) } else { $doc.RemovePersonalInformation = $true }
  $path = Join-Path $out "$name.docx"
  $doc.SaveAs2([ref][string]$path, [ref]16)
  $text = $doc.Paragraphs | ForEach-Object { $_.Range.Text }
  [IO.File]::WriteAllText((Join-Path $out "$name.paragraphs.json"), (ConvertTo-Json @($text)), (New-Object Text.UTF8Encoding $false))
}
try {
  $doc = New-Policy 1; Save-Policy $doc 'retention-v1'; $doc.Close([ref]0)
  $doc = New-Policy 2; Save-Policy $doc 'retention-v2'
  $doc.TrackRevisions = $true
  [void]$doc.Content.Find.Execute('Example Company', $false, $false, $false, $false, $false, $true, 0, $false, 'Sample Company', 1)
  Save-Policy $doc 'retention-tracked'; $doc.Close([ref]0)
} catch { "FAILED: $_ at $($_.InvocationInfo.ScriptLineNumber)" } finally { $word.Quit([ref]0); [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word) }
$word = $null; [GC]::Collect(); [GC]::WaitForPendingFinalizers(); Start-Sleep -Milliseconds 1500
foreach ($id in $mine) { if (Get-Process -Id $id -ErrorAction SilentlyContinue) { Stop-Process -Id $id -Confirm:$false; Start-Sleep -Milliseconds 500 } }
"Still running: $((@(Get-Process WINWORD -ErrorAction SilentlyContinue).Id) -join ',')"
