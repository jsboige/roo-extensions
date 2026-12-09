# measure-wsl-commit.Tests.ps1 - guards scripts/diagnostic/measure-wsl-commit.ps1 (#5222)
#
# Three layers:
#   - static (every platform, runs in unit-pester on ubuntu): the script
#     parses, its param contract holds, it is locale-proof by construction
#     (CIM property names, never Get-Counter - #2992) and READ-ONLY by
#     construction: the only write is -OutputFile, and nothing in the file
#     may stop a process, change a service or ask wsl.exe for a mutating
#     command.
#   - pure functions (every platform): the .wslconfig and probe parsers, the
#     wsl.exe argument builder and text decoder, the derived verdicts. The
#     cases carry the measured numbers of both seats, so the two exit
#     criteria of #5222 are pinned on real figures.
#   - live (Windows only): the script runs as a powershell.exe 5.1 child on
#     whatever WSL the host has - none, distros without a running one, or a
#     live VM - and must exit 0 with a document of the agreed shape.
#
# The transports pinned here are the ones that failed on ai-01 while writing
# the script (08/12), each in a way that produced a silent wrong answer:
#   - wsl.exe takes the -d value literally, quotes included: `-d "Ubuntu"`
#     answers WSL_E_DISTRO_NOT_FOUND, so a simple distro name is never quoted.
#   - under .NET Framework, Process.StandardInput writes the console input
#     encoding's preamble into the pipe first (sh answers "\ufeffecho: not
#     found"), so the guest script never travels on stdin: it is base64 on the
#     command line.
#   - a /proc/<pid> file that vanishes between listing and open aborts a gawk
#     run that opens it as a file operand, so awk only reads a stream the
#     shell pipes into it.
#   - the maps permission field is rwxp|s: the 4th character carries
#     private/shared, the 3rd is the exec bit.

BeforeAll {
    $scriptPath = Join-Path $PSScriptRoot '..\..\diagnostic\measure-wsl-commit.ps1'

    $tokens = $null
    $parseErrors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile(
        (Resolve-Path $scriptPath).Path, [ref]$tokens, [ref]$parseErrors)
    $scriptText = Get-Content -Raw -Path $scriptPath
    # Full-line comments are prose; the guards below apply to code only.
    $codeText = ($scriptText -split "`n" | Where-Object { $_ -notmatch '^\s*#' }) -join "`n"
}

Describe 'measure-wsl-commit.ps1 - static contract (all platforms)' {
    It 'parses without error' {
        $parseErrors | Should -BeNullOrEmpty
    }

    It 'exposes OutputFile / Top / NoGuest / Json parameters' {
        $paramNames = $ast.ParamBlock.Parameters.Name.VariablePath.UserPath
        $paramNames | Should -Contain 'OutputFile'
        $paramNames | Should -Contain 'Top'
        $paramNames | Should -Contain 'NoGuest'
        $paramNames | Should -Contain 'Json'
    }

    It 'is ASCII without BOM (5.1 reads a BOM-less ASCII file on every code page)' {
        $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path $scriptPath).Path)
        @($bytes | Where-Object { $_ -gt 127 }).Count | Should -Be 0
        ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) | Should -BeFalse
    }

    It 'is locale-proof: reads commit counters via CIM, never Get-Counter' {
        $codeText | Should -Not -Match 'Get-Counter'
        $codeText | Should -Match 'Win32_PerfFormattedData_PerfOS_Memory'
        $codeText | Should -Match 'CommittedBytes'
        $codeText | Should -Match 'CommitLimit'
        $codeText | Should -Match 'Win32_PerfFormattedData_HvStats_HyperVHypervisorPartition'
    }

    It 'is read-only: the only write targets -OutputFile' {
        # The instrument observes a VM that other seats share (Docker, Qdrant,
        # vLLM, CI runners): nothing here may change its state.
        $forbidden = 'Set-Content|Out-File|Add-Content|Remove-Item|Stop-Process|Start-Process|\.Kill\(' +
            '|Restart-Service|Set-Service|Set-CimInstance|Invoke-CimMethod|Invoke-Expression' +
            '|--shutdown|--terminate|--unregister|--uninstall|--set-default-version|--set-version' +
            '|sysctl\s+-w|drop_caches|swapoff|swapon|>\s*/proc/|\stee\s+/proc/'
        $codeText | Should -Not -Match $forbidden
        $writes = [regex]::Matches($codeText, 'WriteAll(Text|Lines)\(')
        $writes.Count | Should -BeGreaterThan 0
        foreach ($w in $writes) {
            $tail = $codeText.Substring($w.Index, [Math]::Min(40, $codeText.Length - $w.Index))
            $tail | Should -Match 'WriteAll(Text|Lines)\(\$OutputFile'
        }
    }

    It 'never writes to the guest probe on stdin: the script travels base64 on the command line' {
        $codeText | Should -Not -Match 'StandardInput\.(Write|WriteLine|AutoFlush)'
        $codeText | Should -Match 'ToBase64String'
        $codeText | Should -Match '\| base64 -d \| sh'
    }

    It 'exposes the dot-source hook that defines the functions without running' {
        $codeText | Should -Match "if \(\`$env:WSL_COMMIT_LIB_ONLY -eq '1'\) \{ return \}"
    }

    It 'probes every RUNNING distro, and never starts one' {
        # /proc is filtered by PID namespace: a sibling distro (docker-desktop)
        # hides every process of the other (measured on ai-01: 17 GiB of
        # private writable VMAs in Ubuntu, 194 GiB in docker-desktop).
        $codeText | Should -Match "Where-Object \{ \`$_.State -eq 'Running' \}"
        $codeText | Should -Match 'foreach \(\$d in \$running\)'
        # A spaced name is reported, never sent quoted (#5223 review).
        $codeText | Should -Match 'wsl\.exe takes -d literally: not probed'
        $codeText | Should -Match 'wsl\.exe'
        # The only wsl.exe invocations are the read-only listings and the probe.
        $calls = [regex]::Matches($codeText, "Invoke-WslNative ('[^']+'|\()")
        $calls.Count | Should -Be 3
        $calls[0].Groups[1].Value | Should -Be "'--version'"
        $calls[1].Groups[1].Value | Should -Be "'-l -v'"
    }

    It 'reads the per-PID files as a shell-piped stream, never as awk file operands' {
        # A vanished /proc/<pid> entry is a fatal error for gawk as a file
        # operand ("cannot open file ... No such file or directory", measured
        # with CI runners churning): it costs one PID in a stream.
        $codeText | Should -Match 'echo "P \$\{d#/proc/\}"; cat "\$d/status" "\$d/maps" 2>/dev/null; done \| awk'
    }

    It 'reads private/shared from the 4th character of the maps permission field' {
        $codeText | Should -Match 'substr\(\$2, 4, 1\) == "p"'
        $codeText | Should -Not -Match 'substr\(\$2, 3, 1\) == "s"'
    }

    It 'carries both exit criteria of #5222 and the VmData self-check' {
        $codeText | Should -Match 'CommitOverMemoryMax = 1\.5'
        $codeText | Should -Match 'SeatCommitMaxPct = 80'
        $codeText | Should -Match 'private writable VMA sum exceeds VmData'
    }
}

Describe 'measure-wsl-commit.ps1 - pure functions (all platforms)' {
    BeforeAll {
        $env:WSL_COMMIT_LIB_ONLY = '1'
        try {
            . $scriptPath
        } finally {
            Remove-Item Env:WSL_COMMIT_LIB_ONLY -ErrorAction SilentlyContinue
        }
    }

    Context 'ConvertFrom-WslSize (the .wslconfig unit rules: no unit = GB, binary multiples)' {
        It 'parses the units WSL documents' {
            ConvertFrom-WslSize '24GB' | Should -Be 24GB
            ConvertFrom-WslSize '128GB' | Should -Be 128GB
            ConvertFrom-WslSize '512MB' | Should -Be 512MB
            ConvertFrom-WslSize '2TB' | Should -Be 2TB
            ConvertFrom-WslSize '4096KB' | Should -Be 4MB
        }

        It 'defaults the unit to GB and accepts decimals and letter shortcuts' {
            ConvertFrom-WslSize '8' | Should -Be 8GB
            ConvertFrom-WslSize '1.5GB' | Should -Be ([long](1.5 * 1GB))
            ConvertFrom-WslSize '6G' | Should -Be 6GB
            ConvertFrom-WslSize '512M' | Should -Be 512MB
        }

        It 'returns null on anything that is not a size' {
            ConvertFrom-WslSize 'abc' | Should -BeNullOrEmpty
            ConvertFrom-WslSize '' | Should -BeNullOrEmpty
        }
    }

    Context 'ConvertFrom-WslConfig' {
        It 'reads the po-2023 file: memory=, a custom swapFile, reclaim under [experimental]' {
            $r = ConvertFrom-WslConfig @(
                '[wsl2]',
                'memory=24GB',
                'swapFile=C:\wsl-swap\swap.vhdx',
                '# a comment = 1GB',
                '',
                '[experimental]',
                'autoMemoryReclaim=gradual',
                'vmIdleTimeout=-1')
            $r.MemoryBytes | Should -Be 24GB
            # swapFile names a file; only swap= carries a size.
            $r.SwapBytes | Should -BeNullOrEmpty
            $r.AutoMemoryReclaim | Should -Be 'gradual'
            $r.AutoMemoryReclaimSection | Should -Be 'experimental'
            $r.VmIdleTimeoutMs | Should -Be '-1'
        }

        It 'reads the ai-01 file: reclaim declared under [wsl2]' {
            $r = ConvertFrom-WslConfig @(
                '[wsl2]',
                'memory=128GB',
                'swap=32GB',
                'vmIdleTimeout=-1',
                'autoMemoryReclaim=gradual')
            $r.MemoryBytes | Should -Be 128GB
            $r.SwapBytes | Should -Be 32GB
            $r.AutoMemoryReclaim | Should -Be 'gradual'
            $r.AutoMemoryReclaimSection | Should -Be 'wsl2'
        }

        It 'ignores case and spacing, and reports nothing when the file has no key' {
            $r = ConvertFrom-WslConfig @('[WSL2]', '  MEMORY = 6GB ', 'SWAP=0')
            $r.MemoryBytes | Should -Be 6GB
            $r.SwapBytes | Should -Be 0
            $r.AutoMemoryReclaim | Should -BeNullOrEmpty
            $r.AutoMemoryReclaimSection | Should -BeNullOrEmpty
            $e = ConvertFrom-WslConfig @()
            $e.MemoryBytes | Should -BeNullOrEmpty
            $e.VmIdleTimeoutMs | Should -BeNullOrEmpty
        }
    }

    Context 'ConvertFrom-WslBytes (wsl.exe speaks UTF-16LE, the guest speaks UTF-8)' {
        It 'decides UTF-16LE on the NUL-interleaved bytes of a wsl.exe message, accents included' {
            $bytes = [System.Text.Encoding]::Unicode.GetBytes("Code d'erreur : Wsl/Service/WSL_E_DISTRO_NOT_FOUND")
            ConvertFrom-WslBytes $bytes | Should -Be "Code d'erreur : Wsl/Service/WSL_E_DISTRO_NOT_FOUND"
        }

        It 'decides UTF-8 on the bytes of a guest record and leaves no input alone' {
            $utf8 = (New-Object System.Text.UTF8Encoding($false)).GetBytes("I Committed_AS 53044220`nR 6.6.87.2`n")
            ConvertFrom-WslBytes $utf8 | Should -Be "I Committed_AS 53044220`nR 6.6.87.2`n"
            ConvertFrom-WslBytes @() | Should -Be ''
            ConvertFrom-WslBytes $null | Should -Be ''
        }
    }

    Context 'Get-WslProbeArguments (the wsl.exe transport)' {
        It 'passes a simple distro name unquoted, the script base64-encoded, LF only' {
            $arg = Get-WslProbeArguments -Distro 'Ubuntu' -Script "echo a`r`necho 'b c'`r`n"
            $arg.StartsWith('-d Ubuntu -u root -e sh -c "echo ') | Should -BeTrue
            $arg | Should -Not -Match '-d "'
            $arg.EndsWith('| base64 -d | sh"') | Should -BeTrue
            $b64 = [regex]::Match($arg, 'echo ([A-Za-z0-9+/=]+) \| base64').Groups[1].Value
            $decoded = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64))
            $decoded | Should -Be "echo a`necho 'b c'`n"
        }

        It 'builds no argument line for a distro name that contains whitespace' {
            # wsl.exe takes -d literally, quotes included: -d "Ubuntu" answers
            # WSL_E_DISTRO_NOT_FOUND (measured by po-2023, WSL 3.0.5.0).
            Get-WslProbeArguments -Distro 'Ubuntu 22.04' -Script 'true' | Should -BeNullOrEmpty
        }

        It 'emits no character a Windows command line would reinterpret besides the delimiters' {
            # The payload is pure base64: no quote, no backslash, no newline.
            $arg = Get-WslProbeArguments -Distro 'docker-desktop' -Script ('echo "x`ny`rz" | tr ''a'' "b"' + "`n" * 3)
            $payload = [regex]::Match($arg, 'echo ([A-Za-z0-9+/=]+) \| base64').Groups[1].Value
            $payload.Length | Should -BeGreaterThan 20
            ($arg.Replace($payload, '')) | Should -Be '-d docker-desktop -u root -e sh -c "echo  | base64 -d | sh"'
        }
    }

    Context 'ConvertFrom-GuestProbeOutput (the probe line protocol)' {
        BeforeAll {
            $sample = @(
                'R 6.6.87.2-microsoft-standard-WSL2',
                "N Ubuntu`r",
                'U 414421.18',
                'I MemTotal 131901484',
                'I Committed_AS 171883760',
                'I SwapTotal 33554432',
                'I SwapFree 10825056',
                'K vm.overcommit_memory 1',
                'K vm.overcommit_ratio 50',
                'S 1 0 0 0 0 0 1 systemd',
                'S 22138 47472928 16093184 15458304 0 47499264 38 qdrant',
                'S 4853 8880128 1048576 1048576 0 20401000 70 vllm',
                'S 7 1024 512',
                'Z unknown record',
                'M 22138 47472928 1024 47471904',
                'M 9000 4096 2048 4096',
                "M 4853 8388608 0 8380000`r",
                'not a record',
                ''
            ) -join "`n"
            $script:probe = ConvertFrom-GuestProbeOutput $sample
        }

        It 'reads identity, meminfo and sysctls' {
            $probe.Kernel | Should -Be '6.6.87.2-microsoft-standard-WSL2'
            $probe.Distro | Should -Be 'Ubuntu'
            $probe.UptimeSec | Should -Be 414421.18
            $probe.MemInfoKB['Committed_AS'] | Should -Be 171883760
            $probe.MemInfoKB['MemTotal'] | Should -Be 131901484
            $probe.Sysctl['vm.overcommit_memory'] | Should -Be '1'
            $probe.Sysctl['vm.overcommit_ratio'] | Should -Be '50'
        }

        It 'merges the S and M records of a PID, full name included' {
            $q = $probe.Processes | Where-Object { $_.Pid -eq '22138' }
            $q.Name | Should -Be 'qdrant'
            $q.VmDataKB | Should -Be 47472928
            $q.RssAnonKB | Should -Be 15458304
            $q.PrivateWritableKB | Should -Be 47472928
            $q.SharedWritableKB | Should -Be 1024
            $q.AnonPrivateWritableKB | Should -Be 47471904
        }

        It 'keeps a PID that has only one kind of record, and drops malformed and unknown lines' {
            $sOnly = $probe.Processes | Where-Object { $_.Pid -eq '1' }
            $sOnly.Name | Should -Be 'systemd'
            $sOnly.PrivateWritableKB | Should -Be 0
            $mOnly = $probe.Processes | Where-Object { $_.Pid -eq '9000' }
            $mOnly.Name | Should -Be '?'
            $mOnly.AnonPrivateWritableKB | Should -Be 4096
            @($probe.Processes | Where-Object { $_.Pid -eq '7' }).Count | Should -Be 0
            @($probe.Processes).Count | Should -Be 4
        }

        It 'parses numbers in the invariant culture' {
            $prev = [System.Threading.Thread]::CurrentThread.CurrentCulture
            try {
                [System.Threading.Thread]::CurrentThread.CurrentCulture = [System.Globalization.CultureInfo]::GetCultureInfo('fr-FR')
                $fr = ConvertFrom-GuestProbeOutput "U 1234.5`nI Committed_AS 171883760"
                $fr.UptimeSec | Should -Be 1234.5
                $fr.MemInfoKB['Committed_AS'] | Should -Be 171883760
            } finally {
                [System.Threading.Thread]::CurrentThread.CurrentCulture = $prev
            }
        }

        It 'returns an empty document on empty or failed output' {
            $e = ConvertFrom-GuestProbeOutput ''
            $e.MemInfoKB.Count | Should -Be 0
            @($e.Processes).Count | Should -Be 0
        }
    }

    Context 'Get-NamespaceSummary' {
        BeforeAll {
            $procs = @(
                [pscustomobject]@{ Pid = '1'; Name = 'a'; VmSizeKB = 100; VmDataKB = 90; VmRSSKB = 50; RssAnonKB = 40; VmSwapKB = 10; PrivateWritableKB = 90; SharedWritableKB = 5; AnonPrivateWritableKB = 60 },
                [pscustomobject]@{ Pid = '2'; Name = 'b'; VmSizeKB = 200; VmDataKB = 80; VmRSSKB = 50; RssAnonKB = 40; VmSwapKB = 10; PrivateWritableKB = 80; SharedWritableKB = 5; AnonPrivateWritableKB = 70 },
                [pscustomobject]@{ Pid = '3'; Name = 'c'; VmSizeKB = 300; VmDataKB = 70; VmRSSKB = 50; RssAnonKB = 40; VmSwapKB = 10; PrivateWritableKB = 70; SharedWritableKB = 5; AnonPrivateWritableKB = 20 }
            )
            $script:ns = Get-NamespaceSummary -Distro 'Ubuntu' -Processes $procs -Top 2
            $script:nsEmpty = Get-NamespaceSummary -Distro 'x' -Processes @() -Top 5
        }

        It 'sums every column and ranks the Top by anonymous private writable VMAs' {
            $ns.ProcessCount | Should -Be 3
            $ns.SumVmDataKB | Should -Be 240
            $ns.SumAnonPrivateWritableKB | Should -Be 150
            $ns.SumSharedWritableKB | Should -Be 15
            @($ns.Top).Count | Should -Be 2
            $ns.Top[0].Pid | Should -Be '2'
            $ns.Top[1].Pid | Should -Be '1'
        }

        It 'returns zeros and an empty Top on a namespace without processes' {
            $nsEmpty.ProcessCount | Should -Be 0
            $nsEmpty.SumVmDataKB | Should -Be 0
            @($nsEmpty.Top).Count | Should -Be 0
        }
    }

    Context 'ConvertFrom-WslListVerbose (wsl -l -v, UTF-16 output read as UTF-8)' {
        It 'lists every distro with its state and version' {
            $text = "  NAME`0 `0 `0S`0T`0A`0T`0E`0 `0 `0 `0 `0 `0V`0E`0R`0S`0I`0O`0N`0`r`n`r`n" +
                "* Ubuntu         Running         2`r`n" +
                "  docker-desktop Running         2`r`n" +
                "  Debian         Stopped         1`r`n"
            $d = ConvertFrom-WslListVerbose $text
            @($d).Count | Should -Be 3
            $d[0].Name | Should -Be 'Ubuntu'
            $d[0].State | Should -Be 'Running'
            $d[0].Version | Should -Be 2
            $d[2].Name | Should -Be 'Debian'
            $d[2].State | Should -Be 'Stopped'
        }

        It 'returns nothing on a message that lists no distro' {
            @(ConvertFrom-WslListVerbose "Il n'y a aucune distribution.").Count | Should -Be 0
            @(ConvertFrom-WslListVerbose '').Count | Should -Be 0
        }

        It 'keeps a distro whose name carries a space (#5223 review: (\S+) dropped it silently)' {
            $text = "  NAME            STATE           VERSION`r`n" +
                "  Ubuntu 22.04    Running         2`r`n" +
                "* My Distro       Stopped         1`r`n" +
                "  docker-desktop  Running         2`r`n"
            $d = ConvertFrom-WslListVerbose $text
            @($d).Count | Should -Be 3
            $d[0].Name | Should -Be 'Ubuntu 22.04'
            $d[0].State | Should -Be 'Running'
            $d[1].Name | Should -Be 'My Distro'
            $d[1].Version | Should -Be 1
            $d[2].Name | Should -Be 'docker-desktop'
        }
    }

    Context 'Select-WslVmmem (#5223 review: [0] could pair with another VM)' {
        It 'prefers vmmemWSL over a Hyper-V or Sandbox vmmem listed first' {
            $v = @(
                [pscustomobject]@{ Name = 'vmmem'; Id = 11; PrivateBytes = 1GB },
                [pscustomobject]@{ Name = 'vmmemWSB'; Id = 12; PrivateBytes = 2GB },
                [pscustomobject]@{ Name = 'vmmemWSL'; Id = 13; PrivateBytes = 3GB })
            $r = Select-WslVmmem $v
            $r.Selected.Id | Should -Be 13
            $r.Error | Should -BeNullOrEmpty
        }

        It 'takes a single legacy vmmem entry (older WSL builds name the VM vmmem)' {
            $r = Select-WslVmmem @([pscustomobject]@{ Name = 'vmmem'; Id = 21; PrivateBytes = 1GB })
            $r.Selected.Id | Should -Be 21
            $r.Error | Should -BeNullOrEmpty
        }

        It 'pairs nothing and says why when the WSL entry is ambiguous' {
            $v = @(
                [pscustomobject]@{ Name = 'vmmem'; Id = 31; PrivateBytes = 1GB },
                [pscustomobject]@{ Name = 'vmmemWSB'; Id = 32; PrivateBytes = 2GB })
            $r = Select-WslVmmem $v
            $r.Selected | Should -BeNullOrEmpty
            $r.Error | Should -Match '2 candidates, 0 named vmmemWSL \(vmmem#31, vmmemWSB#32\)'
        }

        It 'is silent when there is no vmmem at all' {
            $r = Select-WslVmmem @()
            $r.Selected | Should -BeNullOrEmpty
            $r.Error | Should -BeNullOrEmpty
            (Select-WslVmmem $null).Error | Should -BeNullOrEmpty
        }
    }

    Context 'Get-WslCommitDerived (the two exit criteria of #5222)' {
        BeforeAll {
            $script:memInfo = @{ MemTotal = 24608624; Committed_AS = 53044220; SwapTotal = 6291456; SwapFree = 6288700; Shmem = 745472 }
        }

        It 'po-2023 (issue figures): commit is 2.187 x memory=, NOT MET; seat 71.94 %, MET' {
            $d = Get-WslCommitDerived -VmmemPrivateBytes (52.48 * 1GB) -VmmemWorkingSetBytes (21.15 * 1GB) `
                -MemoryBytes 24GB -GpaBytes $null -MemInfoKB $memInfo `
                -SeatCommittedBytes (114.89 * 1GB) -SeatCommitLimitBytes (159.70 * 1GB) -AnonPrivateWritableBytes (7.39 * 1GB)
            $d.CommitOverMemoryRatio | Should -Be 2.187
            $d.ExitCriterionCommitMet | Should -BeFalse
            $d.SeatCommitPct | Should -Be 71.94
            $d.ExitCriterionSeatMet | Should -BeTrue
            $d.VmmemShareOfSeatCommitPct | Should -Be 45.68
        }

        It 'po-2023: Committed_AS is 50.59 GiB (the issue prints 53.04 GB), 2.5 GB short of the Windows figure' {
            $d = Get-WslCommitDerived -VmmemPrivateBytes (52.48 * 1GB) -VmmemWorkingSetBytes $null `
                -MemoryBytes 24GB -GpaBytes $null -MemInfoKB $memInfo `
                -SeatCommittedBytes $null -SeatCommitLimitBytes $null -AnonPrivateWritableBytes (7.39 * 1GB)
            $d.GuestCommittedAsBytes | Should -Be (53044220 * 1KB)
            ([Math]::Round($d.GuestCommittedAsBytes / 1e9, 2)) | Should -Be 54.32
            ([Math]::Round($d.GuestCommittedAsBytes / 1GB, 2)) | Should -Be 50.59
            $d.CommitOverCommittedRatio | Should -Be 1.037
            $d.CommitMinusCommittedBytes | Should -Be ([long](52.48 * 1GB - 53044220 * 1KB))
            $d.CommittedMinusAnonPrivateBytes | Should -Be ([long](53044220 * 1KB - 7.39 * 1GB))
            $d.GuestSwapUsedBytes | Should -Be ((6291456 - 6288700) * 1KB)
            $d.GuestShmemBytes | Should -Be (745472 * 1KB)
            $d.SeatCommitPct | Should -BeNullOrEmpty
            $d.CommitMinusGpaBytes | Should -BeNullOrEmpty
        }

        It 'ai-01 (measured 08/12): commit 1.345 x memory=, MET; seat 93.94 %, NOT MET' {
            $ai = @{ MemTotal = 131901484; Committed_AS = 171883760; SwapTotal = 33554432; SwapFree = 0 }
            $d = Get-WslCommitDerived -VmmemPrivateBytes (172.16 * 1GB) -VmmemWorkingSetBytes (105.38 * 1GB) `
                -MemoryBytes 128GB -GpaBytes (33571112 * 4KB) -MemInfoKB $ai `
                -SeatCommittedBytes (364.14 * 1GB) -SeatCommitLimitBytes (387.61 * 1GB) -AnonPrivateWritableBytes (216.7 * 1GB)
            $d.CommitOverMemoryRatio | Should -Be 1.345
            $d.ExitCriterionCommitMet | Should -BeTrue
            $d.SeatCommitPct | Should -Be 93.94
            $d.ExitCriterionSeatMet | Should -BeFalse
            $d.VmmemShareOfSeatCommitPct | Should -Be 47.28
            # The VM addresses more than its cap: commit - GPA > 0 is the #5222 gap.
            $d.CommitMinusGpaBytes | Should -BeGreaterThan 0
            $d.CommitMinusWorkingSetBytes | Should -BeGreaterThan 0
            $d.GuestSwapUsedBytes | Should -Be (33554432 * 1KB)
            $d.CommittedMinusAnonPrivateBytes | Should -BeLessThan 0
        }

        It 'returns nulls, not an exception, when nothing was measured' {
            $d = Get-WslCommitDerived -VmmemPrivateBytes $null -VmmemWorkingSetBytes $null `
                -MemoryBytes $null -GpaBytes $null -MemInfoKB $null `
                -SeatCommittedBytes $null -SeatCommitLimitBytes $null -AnonPrivateWritableBytes $null
            $d.CommitOverMemoryRatio | Should -BeNullOrEmpty
            $d.ExitCriterionCommitMet | Should -BeNullOrEmpty
            $d.ExitCriterionSeatMet | Should -BeNullOrEmpty
            $d.SeatCommitPct | Should -BeNullOrEmpty
            $d.GuestCommittedAsBytes | Should -BeNullOrEmpty
            $d.CommittedMinusAnonPrivateBytes | Should -BeNullOrEmpty
        }

        It 'leaves the GPA and seat ratios null when those inputs are missing' {
            $d = Get-WslCommitDerived -VmmemPrivateBytes (10 * 1GB) -VmmemWorkingSetBytes $null `
                -MemoryBytes 24GB -GpaBytes 0 -MemInfoKB $null `
                -SeatCommittedBytes $null -SeatCommitLimitBytes $null -AnonPrivateWritableBytes $null
            $d.CommitOverMemoryRatio | Should -Be 0.417
            $d.ExitCriterionCommitMet | Should -BeTrue
            $d.CommitMinusGpaBytes | Should -BeNullOrEmpty
            $d.SeatCommitPct | Should -BeNullOrEmpty
        }
    }

    Context 'Format-Num / Format-GiB (a comma must never read as a decimal separator)' {
        It 'prints with a decimal point under a comma culture' {
            $prev = [System.Threading.Thread]::CurrentThread.CurrentCulture
            try {
                [System.Threading.Thread]::CurrentThread.CurrentCulture = [System.Globalization.CultureInfo]::GetCultureInfo('fr-FR')
                Format-Num 2.1866666 '0.000' | Should -Be '2.187'
                Format-Num 71.9411 '0.00' | Should -Be '71.94'
                Format-GiB 1GB | Should -Be '1.00 GiB'
                Format-GiB 53044220KB | Should -Be '50.59 GiB'
            } finally {
                [System.Threading.Thread]::CurrentThread.CurrentCulture = $prev
            }
        }

        It 'prints n/a for a missing value' {
            Format-Num $null | Should -Be 'n/a'
            Format-GiB $null | Should -Be 'n/a'
        }
    }
}

Describe 'measure-wsl-commit.ps1 - live run (Windows only)' {
    BeforeAll {
        if ($env:OS -eq 'Windows_NT') {
            $runDir = Join-Path ([System.IO.Path]::GetTempPath()) (
                "wslc-test-" + [System.Guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path $runDir -Force | Out-Null
            $resolvedScript = (Resolve-Path $scriptPath).Path
            # Host side only first: bounded on every host, WSL or not.
            $hostJson = Join-Path $runDir 'host.json'
            $childLog = Join-Path $runDir 'child.log'
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $resolvedScript `
                -NoGuest -OutputFile $hostJson 2>&1 |
                ForEach-Object { $_.ToString() } | Set-Content -Path $childLog
            $script:hostExit = $LASTEXITCODE
            $script:hostDoc = if (Test-Path $hostJson) { Get-Content -Raw -Path $hostJson | ConvertFrom-Json } else { $null }
            # Full document with the guest probe: quick when no distro runs.
            $fullJson = Join-Path $runDir 'full.json'
            $fullLog = Join-Path $runDir 'full.log'
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $resolvedScript `
                -Top 3 -OutputFile $fullJson 2>&1 |
                ForEach-Object { $_.ToString() } | Set-Content -Path $fullLog
            $script:fullExit = $LASTEXITCODE
            $script:fullDoc = if (Test-Path $fullJson) { Get-Content -Raw -Path $fullJson | ConvertFrom-Json } else { $null }
            $script:runDir = $runDir
            $script:hostLogText = if (Test-Path $childLog) { (Get-Content -Path $childLog) -join ' | ' } else { 'no log' }
            $script:fullLogText = if (Test-Path $fullLog) { (Get-Content -Path $fullLog) -join ' | ' } else { 'no log' }
        }
    }

    AfterAll {
        if ($env:OS -eq 'Windows_NT' -and (Test-Path $script:runDir)) {
            Remove-Item -Recurse -Force $script:runDir
        }
    }

    It 'the 5.1 child exits 0 on both runs and writes a UTF-8 document without BOM' -Skip:($env:OS -ne 'Windows_NT') {
        $hostExit | Should -Be 0 -Because "host-only run output was: $hostLogText"
        $fullExit | Should -Be 0 -Because "full run output was: $fullLogText"
        $bytes = [System.IO.File]::ReadAllBytes((Join-Path $runDir 'full.json'))
        ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) | Should -BeFalse
    }

    It 'the document carries the agreed top-level keys' -Skip:($env:OS -ne 'Windows_NT') {
        foreach ($k in @('Machine', 'GeneratedUtc', 'Wsl', 'Host', 'Guest', 'Namespaces', 'Derived', 'Errors')) {
            $fullDoc.PSObject.Properties.Name | Should -Contain $k
        }
        $hostDoc.PSObject.Properties.Name | Should -Contain 'Wsl'
    }

    It 'reports WSL as absent, present, or present without a running distro' -Skip:($env:OS -ne 'Windows_NT') {
        foreach ($doc in @($hostDoc, $fullDoc)) {
            @('absent', 'present', 'no-running-distro') | Should -Contain $doc.Wsl.State
        }
        # -NoGuest never turns the state into no-running-distro: it did not look.
        if ($hostDoc.Wsl.State -eq 'no-running-distro') { throw 'NoGuest must not probe distros' }
    }

    It 'the host half holds on a Windows seat: commit within the limit, vmmem when it exists' -Skip:($env:OS -ne 'Windows_NT') {
        $fullDoc.Host.CommittedBytes | Should -BeGreaterThan 0
        $fullDoc.Host.CommitLimitBytes | Should -BeGreaterThan 0
        $fullDoc.Host.CommittedBytes | Should -BeLessThan ($fullDoc.Host.CommitLimitBytes + 1)
        $fullDoc.Host.TotalVisibleMemoryBytes | Should -BeGreaterThan 0
        $fullDoc.Derived.SeatCommitPct | Should -BeGreaterThan 0
        $fullDoc.Derived.ExitCriterionSeatMet | Should -Not -BeNullOrEmpty
        foreach ($e in @($fullDoc.Host.Errors)) {
            # A missing hypervisor counter class is a fact of the host, not a
            # defect of the instrument; a host-counter failure is not allowed.
            $e | Should -Not -Match '^host counters'
        }
        if (@($fullDoc.Host.Vmmem).Count -gt 0 -and $fullDoc.Wsl.Config -and $fullDoc.Wsl.Config.MemoryBytes) {
            $fullDoc.Derived.CommitOverMemoryRatio | Should -BeGreaterThan 0
            $fullDoc.Derived.ExitCriterionCommitMet | Should -Not -BeNullOrEmpty
        }
    }

    It 'with a running distro: guest counters and one namespace per running distro, VmData self-check clean' -Skip:($env:OS -ne 'Windows_NT') {
        $running = @($fullDoc.Wsl.Distros | Where-Object { $_.State -eq 'Running' })
        if ($running.Count -eq 0) {
            Set-ItResult -Skipped -Because "no running WSL distro on $env:COMPUTERNAME (Wsl.State=$($fullDoc.Wsl.State))"
        }
        $fullDoc.Guest.MemInfoKB.Committed_AS | Should -BeGreaterThan 0
        $fullDoc.Derived.GuestCommittedAsBytes | Should -Be ([double]$fullDoc.Guest.MemInfoKB.Committed_AS * 1KB)
        $fullDoc.Guest.Sysctl.'vm.overcommit_memory' | Should -Match '^[012]$'
        $fullDoc.Guest.Kernel | Should -Match '\S'
        @($fullDoc.Namespaces).Count | Should -Be $running.Count
        foreach ($n in $fullDoc.Namespaces) {
            $n.ProcessCount | Should -BeGreaterThan 0
            $n.SumVmDataKB | Should -BeGreaterThan 0
            # VmData is the kernel's count of every readable+writable VMA.
            $n.SumPrivateWritableKB | Should -BeLessThan ($n.SumVmDataKB * 1.05 + 1)
            @($n.Top).Count | Should -BeLessOrEqual 3
        }
        foreach ($e in @($fullDoc.Errors)) {
            $e | Should -Not -Match 'guest probe|maps read inconsistent' -Because 'a running distro must be probed cleanly'
        }
    }
}
