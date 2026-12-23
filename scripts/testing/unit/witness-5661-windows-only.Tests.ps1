# Negative witness W1 (#5661) - throwaway branch wt/5661-witness-w1, never merged.
# A Windows-only test in scripts/testing/unit: only unit-pester (ubuntu) globs this
# directory, where the It -Skips itself, and no Windows job runs this file.
# Expected: the pester-census job goes red naming this file and this test.
Describe 'witness W1 (#5661)' {
    It 'windows only, no Windows step runs this file' -Skip:($env:OS -ne 'Windows_NT') {
        $true | Should -BeTrue
    }
}
