# Security and responsible use

For a vulnerability, use GitHub Security > Report a vulnerability when private reporting
is enabled. Otherwise contact the repository owner to establish a private channel before
sharing sensitive details. Non-sensitive abuse or licensing concerns may use an issue.
Never publish credentials, VPN configurations, proxy URLs with secrets, or runtime state.

The service is a local route API, not a public open proxy. Keep its host ports on loopback.
Use networks and destinations only with the required authorization. Distribution licenses
and technical reachability do not override provider or destination terms.

GitHub secret scanning and push protection complement the existing Gitleaks workflow.
Checks cannot establish that a dependency or every historical image is free of secrets.
Third-party distribution notices and source delivery are described in `third_party/`.
