# Security

Inferni Token Saver lets an AI assistant read files on your PC, so security problems matter.

## Reporting a problem

Please don't open a public issue for a security problem. Message the maintainers privately on the
[Inferni Discord](https://discord.gg/WW8snzSW68), or use GitHub's **Report a vulnerability** button on
the Security tab of this repository.

Examples of what to report:

- A secret (token, password, key) reaching the AI or the local model despite redaction, or a `.env`, key or credentials file being readable.
- A way to read files outside the allowed `roots`, or to make `summarize_url` fetch addresses on your own network.
- Instructions inside a file or web page changing what the tools do.

## Design

- Every tool is read-only except save_handoff, which only writes notes into its own folder.
- Files are only read inside the folders in `roots`; secret files are refused outright.
- Talks to the AI app over stdio and opens no network ports. It only connects to your local model app (Ollama or LM Studio) and, for summarize_url, the page you asked for.
