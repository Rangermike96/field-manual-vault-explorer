# Third-party notices

field-manual-vault-explorer is MIT licensed (see `LICENSE`). It bundles the following unmodified third-party files so it works offline. Each keeps its own license, and the full license text ships next to the files.

| Component | Version | License | Files | License text |
| --- | --- | --- | --- | --- |
| [PDF.js](https://github.com/mozilla/pdf.js) prebuilt viewer, Mozilla | 6.5.438 | Apache-2.0 | `static/vendor/pdfjs/` | `static/vendor/pdfjs/LICENSE` |
| PDF.js bundled data: CMaps (Adobe), standard fonts (Foxit, Liberation), ICC profiles, and WebAssembly decoders (OpenJPEG, JBIG2, QCMS, QuickJS) | as shipped with PDF.js 6.5.438 | BSD-3-Clause, SIL OFL 1.1, and others | `static/vendor/pdfjs/web/` | `LICENSE*` files in `cmaps/`, `standard_fonts/`, `iccs/`, `wasm/` |
| [foliate-js](https://github.com/johnfactotum/foliate-js), John Factotum | commit 78914ae | MIT | `static/vendor/foliate/` | `static/vendor/foliate/LICENSE` |
| [zip.js](https://github.com/gildas-lormeau/zip.js), Gildas Lormeau (vendored by foliate-js) | as shipped with foliate-js | BSD-3-Clause | `static/vendor/foliate/vendor/zip.js` | `static/vendor/foliate/vendor/LICENSE-zip.js` |
| [fflate](https://github.com/101arrowz/fflate), Arjun Barrameda (vendored by foliate-js) | as shipped with foliate-js | MIT | `static/vendor/foliate/vendor/fflate.js` | `static/vendor/foliate/vendor/LICENSE-fflate` |
| [marked](https://github.com/markedjs/marked), MarkedJS and Christopher Jeffrey | 18.4.0 | MIT | `static/vendor/marked.esm.js` | `static/vendor/LICENSE-marked` |
| [Public Sans](https://github.com/uswds/public-sans), The Public Sans Project Authors (via [Fontsource](https://fontsource.org)) | 5.3.0 | SIL OFL 1.1 | `static/fonts/public-sans-*.woff2` | `static/fonts/LICENSE-public-sans` |
| [Source Serif 4](https://github.com/adobe-fonts/source-serif), Adobe (via [Fontsource](https://fontsource.org)) | 5.3.1 | SIL OFL 1.1, Reserved Font Name "Source" | `static/fonts/source-serif-4-*.woff2` | `static/fonts/LICENSE-source-serif-4` |

Python dependencies are installed from PyPI when the image is built and are not stored in this repository: FastAPI and Starlette (MIT), Uvicorn (BSD-3-Clause), httpx (BSD-3-Clause), NumPy (BSD-3-Clause), python-multipart (Apache-2.0), sqlite-vec (MIT or Apache-2.0), Pillow (MIT-CMU), and pypdfium2 (Apache-2.0 or BSD-3-Clause), which includes a build of Google's PDFium (BSD-3-Clause and Apache-2.0, with third-party components under similar permissive licenses). All are permissive licenses; none places copyleft obligations on this project or on images built from it.

## The vault itself

This repository contains no publications, no index data and no files from the Field Manual Vault. Users download the vault themselves from [T.REX ARMS](https://www.trex-arms.com/field-manual-vault/download). The publications are U.S. Government works; the collection, conversions, index and citation map are the work of T.REX ARMS.

"T.REX ARMS" is used here only to name the collection this tool reads. This project is not affiliated with or endorsed by T.REX ARMS.
