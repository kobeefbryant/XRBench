$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $root 'openxr_simulator'
$build = Join-Path $root 'build'
$vkInc = Join-Path $root 'vulkan_headers\include'

Copy-Item -LiteralPath (Join-Path $root 'xrbench_shm.h') -Destination (Join-Path $src 'src\xrbench_shm.h') -Force
Copy-Item -LiteralPath (Join-Path $root 'xrbench_viewer.cpp') -Destination (Join-Path $src 'src\xrbench_viewer.cpp') -Force
Copy-Item -LiteralPath (Join-Path $root 'xrbench_launcher.cpp') -Destination (Join-Path $src 'src\xrbench_launcher.cpp') -Force
Copy-Item -LiteralPath (Join-Path $root 'xrbench.ico') -Destination (Join-Path $src 'src\xrbench.ico') -Force
Copy-Item -LiteralPath (Join-Path $root 'xrbench_icon.rc') -Destination (Join-Path $src 'src\xrbench_icon.rc') -Force

$cmake = $null
$cmd = Get-Command cmake -ErrorAction SilentlyContinue
if ($cmd) {
    $cmake = $cmd.Source
}
if (-not $cmake) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (Test-Path -LiteralPath $vswhere) {
        $vsInst = & $vswhere -latest -products * -property installationPath 2>$null
        if ($vsInst) {
            $cand = Join-Path $vsInst 'Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe'
            if (Test-Path -LiteralPath $cand) { $cmake = $cand }
        }
    }
}
if (-not $cmake) { throw 'cmake.exe not found. Install CMake or Visual Studio 2022 C++ CMake tools.' }

& $cmake -S $src -B $build -G 'Visual Studio 17 2022' -A x64 `
    -DBUILD_TESTING=OFF `
    "-DSIMXR_VULKAN_INCLUDE_DIR=$vkInc"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $cmake --build $build --config Release --target openxr_simulator xrbench_viewer XRBench --parallel
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Copy-Item -LiteralPath (Join-Path $src 'bin\XRBench.exe') -Destination (Join-Path (Split-Path -Parent $root) 'XRBench.exe') -Force
exit 0
