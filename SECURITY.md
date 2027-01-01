# Security

## Scope

Polywitness reads public venue data. It takes no account keys and signs no orders or transactions. Its recording, collection and reporting commands write local files.

On the host, the dashboard and tape API listen on loopback. The Linux container option can listen on the container network, and the supplied Compose file publishes the ports only on host loopback. The dashboard only reads unless you start it with `--allow-collect`. The page can then start and stop the collection of public wallet data into local files. That needs a random key, printed once in the terminal and different at each start, and a request from the dashboard's own page on this computer. A program running as you could collect without the dashboard, so the key does not try to stop one. The dashboard fetches a wallet's profile picture from one listed host and passes it on only if its first bytes are those of an image. The Kalshi markets page reads one additional public host only when asked. It sends no wallet address and saves nothing. The MCP server communicates over stdio.

`polywitness phone` is off unless you start it, and it stops after the time you chose. A paired, unlocked phone can open any audit saved on this computer in a window started without `--demo`. The connection and saved audits were tried on an iPhone. Android is untested.

It needs Tailscale on both devices, which keeps the page inside your own private network. Tailscale's HTTPS certificates put the computer's full name in public certificate logs, so that name does not stay private. The phone has read-only access through six routes with fixed parameter lists. It cannot request arbitrary files, collect wallets or download reports. Pairing needs a code from this computer, and typing the phone's own characters on this computer. After that, each session needs the phone's face, fingerprint or PIN. What is saved is one passkey's public part. If the phone's maker syncs passkeys, your other devices on the same account may be able to use it. The session token stays in the page's memory, and a locked page keeps no figures. When the computer stops, the phone can read nothing new and clears its figures within about 45 seconds. If both of our processes are killed by force on Linux or macOS, the private address can stay up with nothing behind it. `tailscale serve status` shows it. A program running as you could replace the saved phone, but such a program can already read everything directly.

[Verification notes](docs/VERIFICATION.md)

## Reporting a vulnerability

Use GitHub's private reporting form for sensitive findings when the repository has it enabled. For findings safe to discuss publicly, open an issue. Include the affected version, the command or feature involved and a minimal reproduction with synthetic data if possible. [Private vulnerability report](https://github.com/arcavalone/polywitness/security/advisories/new), [GitHub issue](https://github.com/arcavalone/polywitness/issues/new)
