# Third-party notices

slurm-pulse is MIT licensed. The Windows release bundle also contains the
following third-party components. They are included under their own licenses;
the MIT license of slurm-pulse does not replace them.

| Component | Version in the v0.1.0 build | License | Project |
|---|---|---|---|
| Python | 3.12 / 3.13 | PSF-2.0 | https://www.python.org/ |
| PySide6 / shiboken6 | 6.9.x | LGPL-3.0 (or GPL-3.0 / commercial) | https://pypi.org/project/PySide6/ |
| Qt 6 | 6.9.x | LGPL-3.0 (some modules have additional terms) | https://www.qt.io/licensing/open-source-lgpl-obligations |
| paramiko | 5.x | LGPL-2.1 | https://pypi.org/project/paramiko/ |
| cryptography | 46.x | Apache-2.0 OR BSD-3-Clause | https://pypi.org/project/cryptography/ |
| bcrypt | 5.x | Apache-2.0 | https://pypi.org/project/bcrypt/ |
| PyNaCl | 1.6.x | Apache-2.0 | https://pypi.org/project/PyNaCl/ |
| cffi | 2.x | MIT | https://pypi.org/project/cffi/ |
| pycparser | 2.x | BSD-3-Clause | https://pypi.org/project/pycparser/ |
| invoke | 3.x | BSD-2-Clause | https://pypi.org/project/invoke/ |
| PyYAML | 6.x | MIT | https://pypi.org/project/PyYAML/ |
| setuptools | 80.x | MIT | https://pypi.org/project/setuptools/ |
| importlib_metadata | 8.x | Apache-2.0 | https://pypi.org/project/importlib-metadata/ |
| keyring | 25.x | MIT | https://pypi.org/project/keyring/ |
| jaraco.classes / jaraco.context / jaraco.functools | 3.x / 0.x / 4.x | MIT | https://pypi.org/project/jaraco.classes/ |
| more-itertools | 10.x | MIT | https://pypi.org/project/more-itertools/ |
| zipp | 3.x | MIT | https://pypi.org/project/zipp/ |
| pywin32-ctypes | 0.2.x | BSD-3-Clause | https://pypi.org/project/pywin32-ctypes/ |
| typing_extensions | 4.x | PSF-2.0 | https://pypi.org/project/typing-extensions/ |
| PyInstaller bootloader | 6.x | GPL-2.0 with the PyInstaller bootloader exception | https://pyinstaller.org/en/stable/license.html |
| OpenSSL (bundled by cryptography) | see cryptography wheel | Apache-2.0 | https://www.openssl.org/source/license.html |
| Microsoft Visual C++ runtime DLLs | see Python/Qt wheels | Microsoft redistributable terms | https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist |

## LGPL / Qt compliance

The release is a one-directory ("onedir") build: Qt and PySide6 are shipped as
separate DLLs under `_internal` (PySide6 itself in `_internal/PySide6`), not
statically linked into `slurm-pulse.exe`. Users may replace those DLLs with
compatible versions of the same libraries. The slurm-pulse source is provided in
this repository under the MIT license; the corresponding source for the LGPL
components is available from the upstream projects linked above.

No changes were made to Qt, PySide6, paramiko or other third-party source code.
If you redistribute this bundle, keep this notice, the upstream license texts
and the LGPL relinking information with it.

## Full license texts

This file is a summary, not legal advice. Full license texts are distributed
with the respective packages and are also available from the project links
above. For a release audit, install the exact versions listed in the build
metadata (`VERSION.txt`) and read the `LICENSE` files in each package.
