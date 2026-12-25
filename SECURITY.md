# Security

## Scope

Polywitness reads public venue data. It takes no account keys and signs no orders or transactions. Its recording, collection and reporting commands write local files.

On the host, the dashboard and tape API listen on loopback. The Linux container option can listen on the container network, and the supplied Compose file publishes the ports only on host loopback. The dashboard only reads unless you start it with `--allow-collect`. The page can then start and stop the collection of public wallet data into local files. That needs a random key, printed once in the terminal and different at each start, and a request from the dashboard's own page on this computer. A program running as you could collect without the dashboard, so the key does not try to stop one. The dashboard fetches a wallet's profile picture from one listed host and passes it on only if its first bytes are those of an image. The MCP server communicates over stdio. [Verification notes](docs/VERIFICATION.md)

## Reporting a vulnerability

Use GitHub's private reporting form for sensitive findings when the repository has it enabled. For findings safe to discuss publicly, open an issue. Include the affected version, the command or feature involved and a minimal reproduction with synthetic data if possible. [Private vulnerability report](https://github.com/arcavalone/polywitness/security/advisories/new), [GitHub issue](https://github.com/arcavalone/polywitness/issues/new)
