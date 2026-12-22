# Pyconlyse HTTPS on Everest

On Everest open [the local console](https://127.0.0.1:5443/experiment-preparation). On other lab computers open [Pyconlyse](https://10.20.30.202:5443/experiment-preparation). Use the same address each time. Browser sessions and locally saved holders are specific to the origin. Sign in again when switching from HTTP. For a holder already exported from the old page, choose **Define samples → Import → Save layout**. The exported JSON may contain operator voice notes.

**Record voice** asks for microphone permission. The browser records up to 60 seconds. Audio can also be attached as WebM, Ogg, MP4 or WAV up to 1 MiB. Select the spoken language (Russian, French, English or Mandarin Chinese). After **Stop recording** or **Attach audio**, VD2 sends mono 16 kHz PCM over HTTPS to the local Whisper process on Everest. The recognition endpoint does not send audio to the internet or write clips to disk. Select another language and press **Transcribe** to retry from the original recording. The language controls transcription, not translation. Check names, numbers, units and chemical formulas before saving the holder or measuring. If recognition fails, the original recording remains attached.

### Local Whisper setup

For another Everest installation, use the Windows Web account. Place [whisper.cpp b5907 x64](https://github.com/ggml-org/whisper.cpp/releases/tag/b5907) and the [multilingual base model](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base.bin) under `%LOCALAPPDATA%\Pyconlyse\speech`. Verify SHA-256 before extraction.

| File | SHA-256 | Destination relative to speech |
| --- | --- | --- |
| whisper-bin-x64.zip | `ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b` | Extract to `b5907`, keeping `Release/whisper-cli.exe` and DLLs together |
| ggml-base.bin | `60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe` | `ggml-base.bin` |

Only one job runs at a time, using two below-normal priority CPU threads. If busy, retry **Transcribe** later. Cancelling stops the browser waiting for a result. An already started local job can finish in the background within its 75-second timeout.

## Other Windows clients

Copy only the public `%LOCALAPPDATA%\Pyconlyse\https\Pyconlyse-Everest.cer` file from Everest to Downloads. Obtain its SHA-256 fingerprint independently from the operator on Everest. Inspect the certificate, expiry, server names and fingerprint before trusting it. Follow the lab's certificate policy. In PowerShell, as the user who runs the browser, use

```powershell
$file = Join-Path $HOME 'Downloads\Pyconlyse-Everest.cer'
Get-FileHash -LiteralPath $file -Algorithm SHA256
```

Only after confirming a match, run

```powershell
Import-Certificate -FilePath $file -CertStoreLocation 'Cert:\CurrentUser\Root'
```

Reopen the browser. Do not ignore certificate warnings. If the site is unreachable, use `Test-NetConnection 10.20.30.202 -Port 5443` to check connectivity. Only peers on 10.20.30.0/24 and the local loopback listener are supported.

## Server

Run `web/start_local.py` once in the Everest user's usual Python environment. The two HTTPS listeners on port 5443 share one Flask and Socket.IO application. Port 5000 redirects GET and HEAD requests to HTTPS and rejects writes and protocol upgrades. Use 5443 directly for API clients, WebSockets and SuperVision. Existing local-only console and VI restrictions still apply. If the certificate or key cannot be loaded, startup fails. Check the certificate trust on the SuperVision computer for the daily clock check.

Initial provisioning on Everest uses `python pyconlyse_https.py` from the web directory with pywin32 and cryptography installed. The private key password uses Windows DPAPI for this Windows account. Never distribute the private folder. The server certificate is valid for one year. To renew during maintenance, stop Web, move the old folder to private backup, provision a new certificate, update each client's trust after verifying the new fingerprint, start Web, and remove only the retired certificate by verified thumbprint.

[Browser microphone requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) · [Microsoft certificate import](https://learn.microsoft.com/en-us/powershell/module/pki/import-certificate)
