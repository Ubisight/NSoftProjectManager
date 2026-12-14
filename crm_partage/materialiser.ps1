param(
    [Parameter(Mandatory)][string]$Candidate,
    [string]$Payload,
    [string]$Target,
    [string]$ExpectedHash
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Write-Cell($cell, $field) {
    $value = [string]$field.value
    if ($value.Length -eq 0) {
        [void]$cell.ClearContents()
    } elseif ($field.dateField) {
        $date = [datetime]::ParseExact($value, 'yyyy-MM-dd', [cultureinfo]::InvariantCulture)
        try { $cell.NumberFormat = 'dd/mm/yyyy' }
        catch { $cell.NumberFormatLocal = 'jj/mm/aaaa' }
        $cell.Value2 = [double]$date.ToOADate()
    } else {
        $cell.NumberFormat = '@'
        $cell.Value2 = "'" + $value
    }
}

function Update-Candidate {
    $plan = Get-Content -LiteralPath $Payload -Encoding UTF8 -Raw | ConvertFrom-Json
    $app = $null
    $book = $null
    try {
        $app = New-Object -ComObject Excel.Application
        $app.Visible = $false
        $app.DisplayAlerts = $false
        $app.EnableEvents = $false
        $app.AskToUpdateLinks = $false
        $app.AutomationSecurity = 3
        $book = $app.Workbooks.Open($Candidate, 0, $false)
        foreach ($update in $plan.updates) {
            $sheet = $book.Worksheets.Item([string]$update.sheet)
            $table = $sheet.ListObjects.Item([string]$update.tableName)
            $row = $null
            if ($update.newRow) {
                $row = $table.ListRows.Add().Range
            } else {
                foreach ($item in $table.ListRows) {
                    if ([string]$item.Range.Cells.Item(1,1).Value2 -ceq $update.id) {
                        $row = $item.Range
                        break
                    }
                }
            }
            if ($null -eq $row) { throw "La fiche $($update.id) est introuvable." }
            foreach ($field in $update.fields) { Write-Cell $row.Cells.Item(1, [int]$field.column) $field }
        }
        $marker = $null
        foreach ($s in $book.Worksheets) { if ($s.Name -ceq '_NSOFT_JOURNAL') { $marker = $s; break } }
        if ($null -eq $marker) {
            $marker = $book.Worksheets.Add()
            $marker.Name = '_NSOFT_JOURNAL'
        }
        $marker.Cells.Item(1,1).Value2 = 'event_id'
        $marker.Cells.Item(1,2).Value2 = 'registry_id'
        $marker.Cells.Item(2,2).Value2 = [string]$plan.registry
        $n = $marker.Cells.Item($marker.Rows.Count, 1).End(-4162).Row + 1
        foreach ($identifier in $plan.events) {
            $marker.Cells.Item($n,1).Value2 = [string]$identifier
            $n++
        }
        $marker.Visible = 2
        [void]$app.Calculate()
        $book.Save()
    } finally {
        if ($null -ne $book) { $book.Close($false) }
        if ($null -ne $app) { $app.Quit() }
        if ($null -ne $book) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($book) }
        if ($null -ne $app) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app) }
    }
}

function Install-Candidate {
    $dir = [IO.Path]::GetDirectoryName($Target)
    $stamp = Join-Path $dir ('~$' + [IO.Path]::GetFileName($Target))
    $near = Join-Path $dir ('.crm-' + [guid]::NewGuid().ToString('N') + '.tmp')
    $guard = $null
    try {
        [IO.File]::Copy($Candidate, $near, $false)
        if ([IO.File]::Exists($stamp)) { throw "Le classeur attend la fermeture d'Excel." }
        $share = [IO.FileShare]::Read -bor [IO.FileShare]::Delete
        $guard = [IO.File]::Open($Target, 'Open', 'ReadWrite', $share)
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $actual = [BitConverter]::ToString($sha.ComputeHash($guard)).Replace('-', '') }
        finally { $sha.Dispose() }
        if ($actual -ine $ExpectedHash) { throw 'Classeur modifie depuis la lecture. Nouvel essai au prochain cycle.' }
        [IO.File]::Replace($near, $Target, [System.Management.Automation.Language.NullString]::Value)
    } finally {
        if ($null -ne $guard) { $guard.Dispose() }
        if ([IO.File]::Exists($near)) { [IO.File]::Delete($near) }
    }
}

try {
    if ($Payload -and !$Target) { Update-Candidate }
    elseif ($Target -and $ExpectedHash) { Install-Candidate }
    else { throw 'Parametres de consolidation incomplets.' }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
