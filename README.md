# Both Ways

A Deaf signer and a hearing speaker share one phone, tablet, or laptop.<br>
Both Ways translates ASL into spoken English and captions the reply. The signer can stop or correct the voice.

## Try it in five minutes

Use Python 3.12 or 3.13 and Chrome. No GPU required for live translation or the sample.

```sh
git clone https://github.com/brabema/both-ways
cd both-ways
python -m venv .venv
```

Activate the environment with `.venv\Scripts\activate.bat` in Windows Command Prompt or `source .venv/bin/activate` on macOS or Linux. Use `python3` to create it if needed.

```sh
python -m pip install -r requirements.txt
python app.py
```

Open [Both Ways](http://127.0.0.1:8920) and choose **Watch a sample conversation**. In this scripted bike shop visit, the signer corrects “Thursday” to “Tuesday.” Sound starts off. No key, camera, or microphone required.

**Go live.** Copy `.env.example` to `.env`, set `SIGN_SPEAK_API_KEY`, restart the server, and refresh. Choose **Start**. The browser remembers the signer's agreement (withdraw in **Options**). The app asks the speaker each time, on screen and aloud. **No, I'll type** keeps their replies on the device and the microphone off.

- Try **Not what I meant**. It stops the voice, crosses out the sentence, and tells the listener it was mistranslated. Sign or type again. **Check before speaking** lets the signer review every translation. Flagged sentences always wait for approval.
- On a laptop, **Open the second screen** gives the other person their own view. **Use a video as the camera** accepts a local clip with the signer's consent. The generated clip is not included.
- **End** closes the session. After three minutes of inactivity, the app pauses to save credit.

## Sign with both hands on one phone

Restart with `python app.py --phone` (requires OpenSSL). Choose **Use a phone** on the computer. Scan the QR code on the same Wi-Fi. The computer creates its own HTTPS certificate. Continue past the warning only if the address matches. If needed, allow Python through the firewall on private networks.

Tap **Sign**. Hand the phone to the other person (back camera) or prop it on the counter (front camera). The phone checks framing locally and counts down before sending video. Rest your hands to finish or tap **Done**. Without tracking, wait for the five-second countdown, sign, then tap **Done**.

## Sign-Speak integration

Requests go to `https://api.sign-speak.com`. The API key stays on the server.

- **POST `/v1/realtime/client_secrets`** requests a 60-second client secret for `iris.5.glance` (30 fps), interim `iris.5.glimpse` (2 Hz), and `asr.1`. Hands-free sessions enable the `sign-activity-detection` beta. Only final sign translations appear.
- **POST `/v1/realtime/calls`** opens the browser's WebRTC call. The phone sends black frames outside signing and marks each turn with `slr.start` and `slr.stop`. A 600 kbit/s video floor counters observed drops to about 30 kbit/s that blurred signs. On exit the browser sends **DELETE** to the returned call URL.
- **POST `/v1/audio/speech`** uses `tts.1` for spoken messages. The mic pauses during playback. Both Ways saves no conversation. Sign-Speak may retain submissions and use them to train its AI.

## Noise tests and optional lip reading

In a live test of six generated sentences with six background voices, captions were mostly correct at equal volume. When the background was 5 dB louder, captions stopped.

On a phone, **Read lips in noise** uses audio and mouth pictures on the computer running the app to isolate the speaker's voice. The mouth pictures go only to that computer and are discarded. It switches on in noise by default. In quieter tests the plain mic did as well or better.

The browser test below used public videos of three speakers and a separate speech recognizer for scoring. Two speakers are well known and may have appeared in training.

| Background | Wrong words with plain mic | With lip reading |
| --- | ---: | ---: |
| One equally loud voice | 31–44% | 4–7% |
| Many voices, 5 dB louder (two speakers tested) | 33–77% | 10–12% |

One request took about 0.6 seconds on a GTX 1080. Lip reading adds about 1.5 seconds to captions.

**Optional setup (NVIDIA GPU).** On Windows first run `python -m pip install torch --index-url https://download.pytorch.org/whl/cu126`. Then run `python -m pip install -r requirements-lips.txt` and `python -m lips` (735 MB download). Restart the server.

## Limits and tests

ASL and English only. Live tests used generated signing and speech. No Deaf signer has tested the app yet. Phone layouts were tested in desktop Chrome. Real phones and Sign-Speak captions with lip reading in real noise remain unverified.

With the server running, install Playwright (`python -m pip install playwright`) and run `python -m unittest discover -s tests`. Tests use installed Chrome headlessly and mock Sign-Speak.

## Licenses

- [MediaPipe Tasks Vision and the pose and face landmark models](static/vision/LICENSE) · Apache-2.0
- Alibaba AV-MossFormer2 and [ClearerVoice-Studio code](lips/model/LICENSE) · Apache-2.0
