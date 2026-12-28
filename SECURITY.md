# Security Policy

**WinQuant (稳赢量化) interacts with real cryptocurrency exchange accounts and live capital.**
Please treat API key management, network exposure, and vulnerability reporting with extreme care.

## Live Deployment Security Baseline

1. **Disable Withdrawals**: Binance API keys configured in WinQuant MUST have **Enable Withdrawals = OFF**. Use WinQuant's built-in connection & permission diagnostic check before switching to `LIVE`.
2. **Strict IP Whitelist**: Bind a static server IP (e.g. AWS Tokyo EIP) in Binance API Management for every live sub-account key.
3. **Never Expose Port `28471` Publicly**: Keep FastAPI bound to `127.0.0.1` and expose production deployments strictly behind Caddy HTTPS + a private VPN mesh (Tailscale / WireGuard) with a strong `STUDIO_API_TOKEN`.
4. **Encrypted Local Vault**: Credentials are encrypted at rest via Fernet (`data/secrets.enc` + `data/.vault.key`). Never commit `.env`, `.env.prod`, `secrets.enc`, or `.vault.key` to Git.
5. **Graduated Rollout**: Always validate strategy and risk changes in `SANDBOX` -> `TESTNET` -> small-capital `LIVE`.

## Reporting a Vulnerability

If you discover a security vulnerability (secret exposure, auth bypass, order execution safety bug, or risk-guard bypass):

- **Do NOT open a public GitHub Issue.**
- Use GitHub's private **Security Advisories** feature on `laolaoshiren/WinQuant` ("Security" -> "Report a vulnerability") or contact the maintainer directly via the email listed in Git commits.
- Include reproduction steps, affected component, and potential impact. We will acknowledge reports promptly and coordinate a fix before public disclosure.
