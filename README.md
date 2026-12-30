# Duck.ai Image Generator

A Python CLI that generates images with **duck.ai** through its internal chat endpoint, `https://duck.ai/duckchat/v1/chat`. By default it uses the `gpt-6-luna` (GPT-6 Luna) model with the prompt `create any image` and saves the finished image to the current directory.

> **Unofficial project.** This tool is not affiliated with DuckDuckGo. The endpoint and protocol are undocumented and may change or stop working at any time.

## Sample Outputs

All images below were generated with `gpt-6-luna` through this script. Results are non-deterministic, so your output will differ. Click an image to open the full-size file; prompts and details are also listed in [`examples/README.md`](examples/README.md).

| **Fox under a glowing mushroom** | **Cozy reading nook** | **Neon city in the rain** |
| :---: | :---: | :---: |
| [![Fox sitting under a glowing mushroom in an enchanted forest](examples/sample-01.jpg)](examples/sample-01.jpg) | [![Cozy reading nook with a sleeping cat, plants, and rain outside the window](examples/sample-02.jpg)](examples/sample-02.jpg) | [![Neon-lit city street at night with reflections on wet pavement](examples/sample-03.jpg)](examples/sample-03.jpg) |
| Default prompt: `create any image` | `a cozy reading nook with warm morning light, rain on the window, lush plants, storybook illustration` | `a neon-lit city street in the rain at night, cinematic cyberpunk atmosphere, reflections on wet pavement` |

## Features

- Sends a prompt to `gpt-6-luna` and reads the image produced by the `GenerateImage` tool over SSE.
- Solves the `X-Vqd-Hash-1` anti-bot challenge with Node.js + jsdom — **no browser required**.
- Fetches a fresh `x-fe-version` and challenge on every run.
- Ignores partial previews (`image-partial`) and saves only the final image with `status: "success"`.
- Detects the real image format (JPEG, PNG, WebP, GIF) and reads dimensions from the image header.
- Needs no account, cookies, tokens, or HAR file; stores no session data.
- Uses timestamped filenames and never overwrites an existing image.
- Retries `HTTP 418/429/5xx` responses after 30 seconds, then 60 seconds.

## Requirements

- Python 3.10+
- Node.js `22.22+` or `24.15+` (Node.js 24 LTS recommended)
- Internet access

## Installation

```bash
git clone https://github.com/<your-username>/duckai-image-generator.git
cd duckai-image-generator

python -m pip install -r requirements.txt
npm ci
```

If you do not have `package-lock.json` or want to refresh dependencies, use `npm install` instead.

> `jsdom` is installed into the local `node_modules/` directory, which is ignored by Git.

## Usage

Generate an image with the default settings and save it in the current directory:

```bash
python duckai_image.py
```

On Windows PowerShell:

```powershell
python .\duckai_image.py
```

Example output:

```text
[*] Model : gpt-6-luna
[*] Prompt: create any image
[*] Output: /path/to/duckai-image-generator
[*] Attempt 1/3: fetching a fresh challenge and sending the prompt to gpt-6-luna...
  Tool call: GenerateImage — ...
  Chat title: Create any image
  Creating image: ...
  Received a partial image preview, waiting for the final image...
  Tool result: Image generated successfully.
  Received final image from the GenerateImage tool.
[OK] Saved image (288,701 bytes, 1254x1254, GPT Image 2.5): /path/to/duckai-image-generator/duckai_gpt-6-luna_20261231_020433.jpg
SAVED_IMAGE=/path/to/duckai-image-generator/duckai_gpt-6-luna_20261231_020433.jpg
```

### Options

| Option | Default | Description |
|---|---|---|
| `--prompt` | `create any image` | Prompt sent to the model |
| `--model` | `gpt-6-luna` | duck.ai model to use |
| `--out-dir` | Current directory | Directory where the image is saved |
| `--attempts` | `3` | Number of attempts for retryable errors |
| `--timeout` | `180` | SSE read timeout in seconds |
| `--user-agent` | Desktop Chrome UA | User-Agent sent to duck.ai |
| `--solver` | `challenge_solver.js` next to the script | Path to the challenge solver |

### Examples

```bash
python duckai_image.py --prompt "a neon city in the rain, cinematic lighting"
python duckai_image.py --prompt "a sleeping fox under a glowing mushroom" --out-dir ./output
python duckai_image.py --model gpt-6-luna --attempts 3 --timeout 180
python duckai_image.py --prompt "a cozy reading nook with warm morning light"
```

`--model` is passed through to duck.ai. Image generation through `GenerateImage` is tested with `gpt-6-luna`; support for other models may vary.

### Environment variables

| Variable | Description |
|---|---|
| `DUCKAI_USER_AGENT` | Overrides the default User-Agent (same as `--user-agent`) |
| `DUCKAI_NODE` | Full path to the `node` executable if Node.js is not on `PATH` |

## How It Works

1. **Fetch the frontend version**

   `GET https://duck.ai/` → read `data-version-tag` and `data-version-sha` from the HTML and build the `x-fe-version` header.

2. **Fetch the challenge**

   `GET https://duck.ai/duckchat/v1/status` with `x-vqd-accept: 1` → the server returns an obfuscated JavaScript challenge, base64-encoded in the `x-vqd-hash-1` response header.

3. **Solve the challenge**

   `challenge_solver.js` evaluates the challenge in Node.js + jsdom with Chrome-like DOM and layout values, then returns:

   ```json
   {
     "server_hashes": ["..."],
     "client_hashes": ["<user-agent>", "<number from DOM probe>", "..."],
     "signals": {},
     "meta": {
       "v": "5",
       "challenge_id": "...",
       "timestamp": "...",
       "debug": "..."
     }
   }
   ```

   The script SHA-256 hashes each entry of `client_hashes`, base64-encodes the digests, and packs the proof as base64(JSON) with `meta.origin`, `meta.stack`, and `meta.duration` added. The result is sent in the `X-Vqd-Hash-1` request header.

   The live challenge is currently seen as `v4` (3 hash pairs) or `v5` (6 hash pairs). The script handles any hash count returned by the server.

4. **Request the image**

   `POST https://duck.ai/duckchat/v1/chat` with `Accept: text/event-stream` and this body:

   ```json
   {
     "model": "gpt-6-luna",
     "messages": [
       {
         "role": "user",
         "content": [
           {"type": "text", "text": "create any image"}
         ]
       }
     ],
     "canUseTools": true,
     "reasoningEffort": "none",
     "canUseApproxLocation": null,
     "canDelegateImageGeneration": null,
     "replySuggestionsVersion": 1,
     "canShowGreeting": false
   }
   ```

   Other important headers include `x-fe-version`, `x-fe-signals`, `x-ddg-journey-id`, `x-duckai-response-id`, `x-duckai-continuation: resubmit-context`, `x-duckai-tool-approval: web-search`, and `x-duckai-consent-purposes: user-location,image-generation,web-search,url-fetch`.

5. **Read the SSE stream and save the image**

   The stream contains events such as `ui-component`, `tool-invocation` (`GenerateImage`), `[PING]`, `[CHAT_TITLE:...]`, and `[DONE]`. The script selects the final event containing `data.b64Image` with `data.status == "success"`, decodes the base64 payload, validates the image signature, and writes the file to disk.

## Project Structure

```text
.
├── .github/
│   └── workflows/
│       └── ci.yml             # Syntax checks on GitHub Actions
├── .gitattributes
├── .gitignore
├── LICENSE                    # MIT
├── README.md
├── challenge_solver.js        # Node + jsdom challenge solver
├── duckai_image.py            # Main CLI script
├── examples/
│   ├── README.md              # Sample prompts and details
│   ├── sample-01.jpg
│   ├── sample-02.jpg
│   └── sample-03.jpg
├── package.json
├── package-lock.json
└── requirements.txt
```

Generated images are named `duckai_<model>_<YYYYMMDD_HHMMSS>.<ext>` and are ignored by Git. Curated showcase images live in `examples/` and are committed intentionally.

## Troubleshooting

| Error | Likely cause | Fix |
|---|---|---|
| `Node.js was not found in PATH` | Node.js is not installed or not on `PATH` | Install Node.js 24 LTS or set `DUCKAI_NODE` |
| `Cannot find module 'jsdom'` | Node dependencies are missing | Run `npm ci` or `npm install` |
| `HTTP 418` / `ERR_CHALLENGE` | Invalid proof, outdated User-Agent, or temporary IP cooldown | Wait a few minutes, update `--user-agent` to a current desktop Chrome UA, and avoid spamming requests |
| `HTTP 429` | Rate limited | Wait and try again later |
| `Model did not return an image` | The model replied with text instead of calling `GenerateImage` | Retry with a more descriptive image prompt |
| `HTTP 400` / `ERR_BAD_REQUEST` | Unsupported model or rejected request payload/headers | Check `--model` and try `gpt-6-luna` |

### Rate Limits

duck.ai scores anonymous requests for abuse. Every rejected request can extend the cooldown. The script waits **30 seconds**, then **60 seconds**, between retries; do not reduce these delays or run many requests in parallel.

## Security and Privacy

- The script does not read HAR files and never reuses captured cookies, tokens, or challenge values.
- Challenge proofs are single-use and tied to the current challenge/timestamp, so they cannot be replayed.
- `.gitignore` excludes `node_modules/`, `.env`, `*.har`, `cookies*.txt`, and generated `duckai_*` images. Check `git status` before pushing.
- The prompt and generated content are sent to DuckDuckGo and its model providers; do not submit sensitive information.

## Disclaimer

- This project uses an undocumented endpoint and may break whenever duck.ai changes its frontend, models, or anti-bot checks.
- Use it in compliance with DuckDuckGo's terms of service and applicable laws. It is intended for personal and educational use only.
- Image quality, generation time, and rate limits are controlled entirely by duck.ai.

## Contributing

Issues and pull requests are welcome. If duck.ai changes its protocol, update `challenge_solver.js` / `duckai_image.py` and include a clear description of the change.

## License

Released under the [MIT License](LICENSE).
