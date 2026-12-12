# Security Policy

## Reporting a vulnerability

Please do not report exploitable vulnerabilities in a public issue. Use GitHub's private vulnerability reporting for this repository when it is available. Otherwise, contact the repository maintainers privately through GitHub.

Include the affected version or commit, the impact, and steps to reproduce the issue. Please avoid including private URLs, credentials, or media in the report unless needed to demonstrate the vulnerability.

## Deployment notes

The API has no built-in authentication. The supplied Compose configuration binds it to localhost; deployments on a network should put it behind an authentication layer. Since callback URLs trigger outbound requests, accept submissions only from trusted clients and use network egress controls to restrict destinations.
