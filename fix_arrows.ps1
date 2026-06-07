Get-ChildItem -Path . -Filter *.py -Recurse | ForEach-Object {
    $content = Get-Content $_.FullName -Raw
    if ($content -match '→') {
        $content = $content -replace '→', '->'
        Set-Content -Path $_.FullName -Value $content -Encoding utf8
        Write-Host "Updated: $($_.FullName)"
    }
}
