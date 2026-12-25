<#
.SYNOPSIS
    Fleet-wide guard for the cp1252 class (#5763, follow-up of #5736): Windows
    PowerShell 5.1 decodes a .ps1 WITHOUT BOM with the ANSI code page. On a
    cp1252 seat, some UTF-8 characters then decode to quote characters, which
    close strings early: the script fails to parse, or worse parses and silently
    skips whole sections.

    Two rules over every tracked .ps1 (archives excluded):
      1. a non-ASCII file without BOM must be listed in ps1-nobom-baseline.txt
         (the files that predate this guard) -- new ones carry a BOM;
      2. no file without BOM, listed or not, may tokenise differently when read
         as cp1252 instead of UTF-8.

    Keep this file ASCII: it has to read the same under any code page.
#>

BeforeAll {
    $script:utf8Strict = [System.Text.UTF8Encoding]::new($false, $true)
    $script:cp1252 = [System.Text.Encoding]::GetEncoding(1252)

    # 'Exempt' = BOM or pure ASCII ; 'Same' = non-ASCII, no BOM, same parse ;
    # 'Differs' = the seat's code page changes what the script means.
    function Get-Cp1252Verdict {
        param([byte[]]$Bytes)

        if ($Bytes.Length -ge 3 -and $Bytes[0] -eq 0xEF -and $Bytes[1] -eq 0xBB -and $Bytes[2] -eq 0xBF) {
            return 'Exempt'
        }
        $ansi = $script:cp1252.GetString($Bytes)
        if ($ansi -cnotmatch '[^\x00-\x7F]') { return 'Exempt' }

        try { $utf = $script:utf8Strict.GetString($Bytes) }
        catch [System.Text.DecoderFallbackException] { return 'Differs' }

        $shapes = foreach ($text in $ansi, $utf) {
            $tokens = $null
            $errors = $null
            $null = [System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
            '{0}/{1}' -f $tokens.Count, $errors.Count
        }
        if ($shapes[0] -eq $shapes[1]) { 'Same' } else { 'Differs' }
    }
}

Describe 'cp1252 fleet guard (#5763)' {
    BeforeAll {
        $root = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path

        $baseline = @{}
        foreach ($line in Get-Content (Join-Path $PSScriptRoot 'ps1-nobom-baseline.txt')) {
            if ($line -and -not $line.StartsWith('#')) { $baseline[$line.Trim()] = $true }
        }

        $tracked = git -C $root -c core.quotepath=false ls-files '*.ps1'
        $script:scanned = 0
        $script:unlisted = [System.Collections.Generic.List[string]]::new()
        $script:differing = [System.Collections.Generic.List[string]]::new()

        foreach ($rel in $tracked) {
            if ($rel -match '^(scripts/_archive|roo-code-customization/archive)/') { continue }
            $path = Join-Path $root $rel
            if (-not (Test-Path -LiteralPath $path)) { continue }
            $script:scanned++
            $verdict = Get-Cp1252Verdict -Bytes ([System.IO.File]::ReadAllBytes($path))
            if ($verdict -eq 'Exempt') { continue }
            if (-not $baseline.ContainsKey($rel)) { $script:unlisted.Add($rel) }
            if ($verdict -eq 'Differs') { $script:differing.Add($rel) }
        }
    }

    It 'scans the tracked scripts (an empty list would pass the two rules vacuously)' {
        $script:scanned | Should -BeGreaterThan 400
    }

    It 'no new non-ASCII .ps1 without a UTF-8 BOM' {
        $script:unlisted -join ', ' | Should -BeNullOrEmpty -Because 'save these files as UTF-8 WITH BOM'
    }

    It 'no .ps1 without BOM reads differently under cp1252' {
        $script:differing -join ', ' | Should -BeNullOrEmpty -Because 'Windows PowerShell 5.1 on a cp1252 seat misreads these files; save them as UTF-8 WITH BOM'
    }
}

Describe 'Get-Cp1252Verdict (negative control)' {
    BeforeAll {
        # U+2014, written as a code point so this file stays ASCII. Its third
        # UTF-8 byte (0x94) is a right double quotation mark in cp1252.
        $script:dash = [string][char]0x2014
        $script:plain = [System.Text.UTF8Encoding]::new($false)
    }

    It 'flags an em-dash inside a double-quoted string' {
        $bytes = $script:plain.GetBytes("Write-Host ""a $script:dash b""`n`$x = 1`n")
        Get-Cp1252Verdict -Bytes $bytes | Should -Be 'Differs'
    }

    It 'tells a harmless comment apart' {
        $bytes = $script:plain.GetBytes("# a $script:dash b`n`$x = 1`n")
        Get-Cp1252Verdict -Bytes $bytes | Should -Be 'Same'
    }

    It 'exempts the same content once it carries a BOM' {
        $bytes = [byte[]](0xEF, 0xBB, 0xBF) + $script:plain.GetBytes("Write-Host ""a $script:dash b""`n")
        Get-Cp1252Verdict -Bytes $bytes | Should -Be 'Exempt'
    }
}
