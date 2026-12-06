# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `master` (0.1.x) | Yes |

## Reporting a Vulnerability

If you discover a security vulnerability in ALForce (for example, arbitrary code execution via malformed Fortran inputs, `.f2cmod` module artifacts, or CLI argument handling), please **do not** open a public issue.

Instead, report it privately via GitHub Security Advisories on the repository (`Security` -> `Advisories` -> `Report a vulnerability`), or contact the maintainers directly with:
- A description of the issue and affected component
- Minimal steps or input to reproduce the issue
- Any suggested remediation if known

## Security Hardening Notes

- `.f2cmod` separate-compilation artifacts use a bounded JSON + zlib format (`F2CMOD_VERSION = 3`, 128 MiB uncompressed payload cap) over `source_checkpoint` schemas and do not execute `pickle` deserialization.
- Generated C++ targets require `-fno-strict-aliasing` by design due to Fortran `void*` / `COMMON` / `EQUIVALENCE` ABI interoperability.
