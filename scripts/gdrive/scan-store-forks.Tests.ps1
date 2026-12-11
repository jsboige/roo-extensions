# scan-store-forks.Tests.ps1 — la sonde est un INVENTAIRE, jamais une mutation
#
# Précedent purge-shared-state-artifacts.Tests.ps1 : l'hôte est pwsh 7 + Pester 5 ;
# la CIBLE tourne en process enfant powershell.exe 5.1, sur le store d'un fixture
# jetable ( -SharedStatePath pointé dessus).
#
# ASSERTIONS EN `throw` (et non `Should -Be`) : le DSL `Should` a changé de forme
# entre Pester 3.4 (dispo en PS 5.1), Pester 5 (CI) et Pester 6 (exige PS 7).
# Un `throw` dans un bloc It est un echec de test dans les TROIS versions, et le
# siege (po-2028) n'a pas pwsh : la suite doit etre executable partout.
#
# MINIMUM RÉEL : Pester 3.4. `BeforeAll`/`AfterAll` existent depuis 3.4 — mais
# seulement À L'INTÉRIEUR d'un `Describe`, ce que cette suite respecte ; une
# suite qui les sortirait au niveau du fichier exigerait 4+.
# MESURÉ le 30/10/2026 sur ce siège : Pester 6.2.0 chargé sous
# PowerShell 5.1.26100.9711 -> 9/9. Les versions 3.4.0 et 5.7.1 sont aussi
# installées ; le runner CI installe Pester sans épinglage.
#
# Scénarios (grain G2, po-2028, 30/10/2026) :
#   1. un jumeau sans canonique  -> état 'canonical-absent'
#   2. un canonique vide + un jumeau plein -> état 'canonical-empty'
#   3. canonique et jumeaux pleins -> état 'content-split'
#   4. un nom SANS marqueur de conflit n'est jamais un jumeau
#   5. le fixture est BIT POUR BIT identique après le passage (contrat lecture seule)
#   6. -Hash calcule l'empreinte SHA-256 d'un jumeau FICHIER
#   7. -Json rend un JSON exploitable ; code de sortie 1 (fork) / 0 (aucun) / 2 (chemin absent)
#   8. la sortie ne prescrit pas de retirer les jumeaux : une ligne de lecture par etat present (#4596)
#   9. sans -SharedStatePath, la racine est ROOSYNC_SHARED_PATH et la sortie le nomme (#5283)
#  10. le JSON porte la racine mesuree et sa source (#5283)
#  11. -SharedStatePath prime sur ROOSYNC_SHARED_PATH : rien ne change pour un appel qui nomme sa racine
#  12. une variable inexistante replie sur les candidats par defaut en le disant, ou rend 2 sans candidat (#5283)
#
# Exécution : pwsh -NoProfile -File scripts/testing/run-pester-tests.ps1 -Path scripts/gdrive/scan-store-forks.Tests.ps1
#             (ou, sur un siege sans pwsh : powershell -NoProfile -Command "Invoke-Pester -Path scripts\gdrive\scan-store-forks.Tests.ps1")

Describe 'scan-store-forks (G2)' {
    BeforeAll {
        $script:RepoRoot = (git -C "$PSScriptRoot\..\.." rev-parse --show-toplevel).Trim()
        $script:SourceScript = Join-Path $script:RepoRoot 'scripts\gdrive\scan-store-forks.ps1'
        $script:Fixtures = New-Object System.Collections.Generic.List[string]

        function Assert-That {
            param([bool]$Condition, [string]$Message)
            if (-not $Condition) { throw $Message }
        }

        function New-ForkFixture {
            $fx = Join-Path $env:TEMP ("forkscan-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
            $ss = Join-Path $fx 'shared-state'
            New-Item -ItemType Directory -Path (Join-Path $ss 'messages') -Force | Out-Null
            New-Item -ItemType Directory -Path (Join-Path $ss 'messages (1)') -Force | Out-Null
            New-Item -ItemType Directory -Path (Join-Path $ss 'messages (2)') -Force | Out-Null
            New-Item -ItemType Directory -Path (Join-Path $ss 'inventories') -Force | Out-Null
            New-Item -ItemType Directory -Path (Join-Path $ss 'inventories (1)') -Force | Out-Null
            New-Item -ItemType Directory -Path (Join-Path $ss 'dashboards') -Force | Out-Null

            # 1. jumeau seul, canonique absent
            Set-Content -LiteralPath (Join-Path $ss '.machine-registry (1).json') -Value '{"machines":{}}' -Encoding ASCII
            # 3. messages : canonique (1 fichier) + jumeaux (2 puis 0)
            Set-Content -LiteralPath (Join-Path $ss 'messages\a.json') -Value '{"id":"a"}' -Encoding ASCII
            Set-Content -LiteralPath (Join-Path $ss 'messages (1)\b.json') -Value '{"id":"b"}' -Encoding ASCII
            Set-Content -LiteralPath (Join-Path $ss 'messages (1)\c.json') -Value '{"id":"c"}' -Encoding ASCII
            # 2. inventories : canonique VIDE + jumeau plein
            Set-Content -LiteralPath (Join-Path $ss 'inventories (1)\i1.json') -Value '{"id":"i1"}' -Encoding ASCII
            # 4. nom sans marqueur de conflit -> jamais un jumeau
            Set-Content -LiteralPath (Join-Path $ss 'notes.md') -Value '# notes' -Encoding ASCII
            Set-Content -LiteralPath (Join-Path $ss 'dashboards\workspace-x.md') -Value '# x' -Encoding ASCII

            $script:Fixtures.Add($fx)
            return $ss
        }

        function Get-TreeFingerprint {
            param([string]$Root)
            $lines = @(Get-ChildItem -LiteralPath $Root -Recurse -Force -File | Sort-Object FullName | ForEach-Object {
                $h = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
                "{0}|{1}|{2}" -f $_.FullName.Substring($Root.Length), $_.Length, $h
            })
            return ($lines -join "`n")
        }

        function Invoke-Scan {
            param([string]$SharedState, [string[]]$ExtraArgs = @())
            $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:SourceScript `
                -SharedStatePath $SharedState @ExtraArgs 2>&1
            return [pscustomobject]@{
                ExitCode = $LASTEXITCODE
                Output   = ($out | Out-String)
            }
        }

        function Invoke-ScanWithEnv {
            # Lance la sonde avec ROOSYNC_SHARED_PATH pose pour l'enfant seul :
            # $EnvValue = chemin de la variable, $null pour qu'elle soit absente.
            # Un siege peut porter la variable dans son propre environnement
            # (po-2024) : la valeur d'avant est toujours rendue.
            param([string]$EnvValue, [string[]]$ExtraArgs = @())
            $previous = [Environment]::GetEnvironmentVariable('ROOSYNC_SHARED_PATH', 'Process')
            try {
                [Environment]::SetEnvironmentVariable('ROOSYNC_SHARED_PATH', $EnvValue, 'Process')
                $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:SourceScript @ExtraArgs 2>&1
                return [pscustomobject]@{
                    ExitCode = $LASTEXITCODE
                    Output   = ($out | Out-String)
                }
            }
            finally {
                [Environment]::SetEnvironmentVariable('ROOSYNC_SHARED_PATH', $previous, 'Process')
            }
        }

        function Get-ResolvedRoot {
            # Le chemin tel que la sonde l'imprime (meme resolution qu'elle).
            param([string]$Path)
            return (Resolve-Path -LiteralPath $Path).Path.TrimEnd('\')
        }
    }

    AfterAll {
        foreach ($fx in $script:Fixtures) {
            if (Test-Path -LiteralPath $fx) {
                Remove-Item -LiteralPath $fx -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }


    It 'detecte un jumeau dont le canonique est ABSENT' {
        $ss = New-ForkFixture
        $r = Invoke-Scan -SharedState $ss
        Assert-That ($r.ExitCode -eq 1) "exit code attendu 1 (fork detecte), obtenu $($r.ExitCode)"
        Assert-That ($r.Output -match 'CANONICAL-ABSENT') "etat canonical-absent absent de la sortie"
        Assert-That ($r.Output -match [regex]::Escape('.machine-registry.json')) "le nom canonique du registre absent de la sortie"
    }

    It 'classe un canonique vide et un jumeau plein en canonical-empty' {
        $ss = New-ForkFixture
        $r = Invoke-Scan -SharedState $ss
        Assert-That ($r.Output -match 'CANONICAL-EMPTY') "etat canonical-empty absent de la sortie"
        Assert-That ($r.Output -match [regex]::Escape('inventories')) "le groupe inventories absent de la sortie"
    }

    It 'classe deux moities pleines en content-split et compte les jumeaux' {
        $ss = New-ForkFixture
        $r = Invoke-Scan -SharedState $ss
        Assert-That ($r.Output -match 'CONTENT-SPLIT') "etat content-split absent de la sortie"
        Assert-That ($r.Output -match 'jumeau \(1\)') "le jumeau (1) absent de la sortie"
        Assert-That ($r.Output -match 'jumeau \(2\)') "le jumeau (2) absent de la sortie"
    }

    It 'ne traite jamais un nom sans marqueur de conflit comme un jumeau' {
        $ss = New-ForkFixture
        $r = Invoke-Scan -SharedState $ss
        Assert-That (-not ($r.Output -match 'notes\.md')) "notes.md ne doit pas etre signale comme jumeau"
        Assert-That (-not ($r.Output -match 'workspace-x')) "workspace-x ne doit pas etre signale comme jumeau"
    }

    It 'ne modifie RIEN : le fixture est identique avant et apres (contrat lecture seule)' {
        $ss = New-ForkFixture
        $before = Get-TreeFingerprint -Root $ss
        $null = Invoke-Scan -SharedState $ss
        $after = Get-TreeFingerprint -Root $ss
        Assert-That ($after -eq $before) "la sonde a modifie le store : le contrat lecture seule est rompu"
    }

    It 'calcule l''empreinte SHA-256 d''un jumeau FICHIER avec -Hash' {
        $ss = New-ForkFixture
        $r = Invoke-Scan -SharedState $ss -ExtraArgs @('-Hash')
        Assert-That ($r.Output -match 'sha256=[0-9A-F]{64}') "aucune empreinte SHA-256 dans la sortie"
    }

    It 'rend un JSON exploitable (groupCount + etats)' {
        $ss = New-ForkFixture
        $r = Invoke-Scan -SharedState $ss -ExtraArgs @('-Json')
        Assert-That ($r.ExitCode -eq 1) "exit code attendu 1, obtenu $($r.ExitCode)"
        $payload = $r.Output | ConvertFrom-Json
        Assert-That ($payload.groupCount -eq 3) "groupCount attendu 3, obtenu $($payload.groupCount)"
        Assert-That ($payload.byState.'canonical-absent' -eq 1) "1 groupe canonical-absent attendu"
        Assert-That ($payload.byState.'canonical-empty' -eq 1) "1 groupe canonical-empty attendu"
        Assert-That ($payload.byState.'content-split' -eq 1) "1 groupe content-split attendu"
        Assert-That (-not [string]::IsNullOrEmpty($payload.groups[0].canonicalRel)) "canonicalRel vide"
    }

    It 'ne prescrit pas de retirer les jumeaux : une ligne de lecture par etat PRESENT' {
        $ss = New-ForkFixture
        $r = Invoke-Scan -SharedState $ss
        # La consigne "archiver puis retirer les jumeaux, UNE SEULE FOIS" a ete
        # refutee sur #4596 : elle ne doit plus etre dans la sortie.
        Assert-That (-not ($r.Output -match 'UNE SEULE FOIS')) "la consigne de retrait unique est encore dans la sortie"
        Assert-That (-not ($r.Output -match 'puis retirer les jumeaux')) "la sortie prescrit encore de retirer les jumeaux"
        Assert-That ($r.Output -match 'Inventaire seul') "la sortie n'annonce pas qu'elle ne prescrit aucun geste"
        Assert-That ($r.Output -match 'CANONICAL-ABSENT \(1 groupe\(s\)\) : .*le seul contenu visible') "pas de ligne de lecture pour canonical-absent"
        Assert-That ($r.Output -match 'CANONICAL-EMPTY \(1 groupe\(s\)\) : ') "pas de ligne de lecture pour canonical-empty"
        Assert-That ($r.Output -match 'CONTENT-SPLIT \(1 groupe\(s\)\) : .*partage entre sieges') "pas de ligne de lecture pour content-split"
        # empty-both : aucun groupe de cet etat dans le fixture -> aucune ligne.
        Assert-That (-not ($r.Output -match 'EMPTY-BOTH \(')) "un etat absent du store ne doit pas avoir de ligne de lecture"
    }

    It 'rend 0 sur un store sans aucun jumeau' {
        $fx = Join-Path $env:TEMP ("forkscan-clean-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
        New-Item -ItemType Directory -Path $fx -Force | Out-Null
        $script:Fixtures.Add($fx)
        Set-Content -LiteralPath (Join-Path $fx 'notes.md') -Value '# notes' -Encoding ASCII
        $r = Invoke-Scan -SharedState $fx
        Assert-That ($r.ExitCode -eq 0) "exit code attendu 0, obtenu $($r.ExitCode)"
        Assert-That ($r.Output -match 'aucune copie de conflit') "la sortie ne devrait pas annoncer de fork"
    }

    It 'rend 2 quand le chemin du store est absent (erreur d''instrument, pas « aucun fork »)' {
        $r = Invoke-Scan -SharedState (Join-Path $env:TEMP ("absent-" + [guid]::NewGuid().ToString('N')))
        Assert-That ($r.ExitCode -eq 2) "exit code attendu 2, obtenu $($r.ExitCode)"
    }

    # --- resolution de la racine (#5283) --------------------------------------
    # Les scenarios 9 a 12 bornent le parcours a -Depth 1 : les forks du fixture
    # sont tous a la racine, et sur un siege qui porte G: une resolution par
    # defaut involontaire parcourerait le VRAI store.

    It 'mesure l''arbre de ROOSYNC_SHARED_PATH quand -SharedStatePath n''est pas fourni, et nomme cette source' {
        $ss = New-ForkFixture
        $r = Invoke-ScanWithEnv -EnvValue $ss -ExtraArgs @('-Depth', '1')
        Assert-That ($r.ExitCode -eq 1) "exit code attendu 1 (fork detecte), obtenu $($r.ExitCode)"
        $resolved = Get-ResolvedRoot -Path $ss
        $expected = "[STORE-FORKS] store : $resolved (source : ROOSYNC_SHARED_PATH)"
        Assert-That ($r.Output -match [regex]::Escape($expected)) "la ligne de racine attendue est absente : $expected"
        Assert-That ($r.Output -match 'CANONICAL-ABSENT') "etat canonical-absent absent de la sortie"
    }

    It 'le JSON porte la racine mesuree et sa source' {
        $ss = New-ForkFixture
        $r = Invoke-ScanWithEnv -EnvValue $ss -ExtraArgs @('-Json', '-Depth', '1')
        $payload = $r.Output | ConvertFrom-Json
        $resolved = Get-ResolvedRoot -Path $ss
        Assert-That ($payload.store -eq $resolved) "store attendu $resolved, obtenu '$($payload.store)'"
        Assert-That ($payload.storeSource -eq 'env') "storeSource attendu 'env', obtenu '$($payload.storeSource)'"
        Assert-That ($payload.groupCount -eq 3) "groupCount attendu 3, obtenu $($payload.groupCount)"
    }

    It '-SharedStatePath prime sur ROOSYNC_SHARED_PATH : un appel qui nomme sa racine ne change pas' {
        $named = New-ForkFixture
        $other = New-ForkFixture
        $r = Invoke-ScanWithEnv -EnvValue $other -ExtraArgs @('-SharedStatePath', $named, '-Depth', '1')
        Assert-That ($r.ExitCode -eq 1) "exit code attendu 1 (fork detecte), obtenu $($r.ExitCode)"
        $resolvedNamed = Get-ResolvedRoot -Path $named
        $resolvedOther = Get-ResolvedRoot -Path $other
        $expected = "[STORE-FORKS] store : $resolvedNamed (source : -SharedStatePath)"
        Assert-That ($r.Output -match [regex]::Escape($expected)) "la ligne de racine attendue est absente : $expected"
        Assert-That (-not ($r.Output -match [regex]::Escape($resolvedOther))) "la sonde a mesure l'arbre de la variable au lieu de -SharedStatePath"
    }

    It 'une variable ROOSYNC_SHARED_PATH inexistante ne suffit pas : repli nomme sur les candidats par defaut, ou code 2' {
        $missing = Join-Path $env:TEMP ("absent-" + [guid]::NewGuid().ToString('N'))
        $r = Invoke-ScanWithEnv -EnvValue $missing -ExtraArgs @('-Depth', '1')
        Assert-That ($r.Output -match 'AVERTISSEMENT : ROOSYNC_SHARED_PATH') "le repli (variable inexistante) n'est pas signale dans la sortie"
        # Les deux candidats codes dans la sonde : sur un siege qui n'en a aucun
        # (CI ubuntu) aucune racine n'est resoluable et la sonde rend 2.
        $aDefaultExists = $false
        foreach ($candidate in @('G:\Mon Drive\Synchronisation\RooSync\.shared-state', 'D:\Mon Drive\Synchronisation\RooSync\.shared-state')) {
            if (Test-Path -LiteralPath $candidate) { $aDefaultExists = $true }
        }
        if ($aDefaultExists) {
            Assert-That ($r.Output -match 'source : defaut') "le repli sur les candidats par defaut n'est pas nomme"
        }
        else {
            Assert-That ($r.ExitCode -eq 2) "exit code attendu 2 (aucune racine resoluable), obtenu $($r.ExitCode)"
        }
    }
}
