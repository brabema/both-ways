# Both Ways

A live conversation between a Deaf person who signs ASL and a hearing person who speaks English, on one phone, tablet or laptop.

- **You sign:** the camera sends the signing to Sign-Speak IRIS 5 in real time. The English sentence is shown to you and spoken aloud.
- **At Start:** the browser remembers the signer's agreement and phone setup. The app asks the other person each time. If they choose to type, their answers stay on the device and the microphone stays off.
- **They speak:** the microphone turns speech into large live captions, word by word.
- **You stay in charge of your voice:** "Not what I meant" stops the voice, says that it was mistranslated, and lets you sign or type again. "Check before speaking" lets you approve each sentence. Sentences the app is unsure about are never spoken by themselves.
- **On a phone:** choose "They hold the phone" (back camera) or "Phone on the counter" (front camera) to sign with both hands after the countdown, then rest your hands or tap Done.
- MediaPipe Tasks Vision and the pose model in `static/vision` (Apache-2.0, see `static/vision/LICENSE`) check framing and movement locally, with a five-second countdown and manual Done if unavailable.
- **In a loud place:** the app notices when the voice hardly stands out from the background and asks to hold the phone closer.
- A second screen can face the hearing person.

## Run

With Python 3.12 or 3.13:

    git clone https://github.com/brabema/both-ways
    cd both-ways
    python -m venv .venv
    .venv\Scripts\activate          (macOS and Linux: source .venv/bin/activate)
    pip install -r requirements.txt
    python app.py

Open http://127.0.0.1:8920. For live translation, copy `.env.example` to `.env` and put your Sign-Speak API key in it. Without a key, "Watch a sample conversation" still works.

The AI-generated signer clip is not included. On a computer, choose **Use a video as the camera** and select your own video with the signer's consent.

## On your phone

    python app.py --phone

Open http://127.0.0.1:8920 on the computer, choose "Use a phone" and scan the code with a phone on the same Wi-Fi. A browser gives camera access only to an https page, so the computer makes its own certificate (this needs OpenSSL, which comes with Git). The phone warns about it once: choose Advanced and continue. The page opens only with the code, which changes at every start, and is not reachable from the internet. If the phone cannot connect, the computer's firewall must allow Python on private networks.

## How it works

The browser opens one WebRTC session with Sign-Speak for sign recognition (`iris.5.glance`), sign activity detection (preview) and speech recognition (`asr.1`). On a phone, the app marks the start and end of signing. The page also sets a floor for the video bitrate: the service's own estimate drops to about 30 kbit/s, and the blurred picture loses signs. The server creates one-time client secrets and calls text to speech (`tts.1`), so the secret key never reaches the browser. The app stores no video, sound or text.

## Measured in noise

Six generated sentences with six other generated voices talking in the background, through the live app: with the background as loud as the speaker, the captions stayed mostly right. With the background 5 dB louder, no captions came at all. That is where the "hold the phone closer" line appears.

## Optional lip reading

With the speaker’s permission, **Read lips in noise** uses sound and mouth pictures on the computer running the app to isolate their voice. The pictures are never saved or sent to Sign-Speak. The phone can also use the plain microphone.

Measured on this computer with public videos of three speakers, played through the app's own page and scored with a separate speech recognizer (not Sign-Speak's):

| Noise | Wrong words, plain | Wrong words, reading lips |
| --- | --- | --- |
| Another voice, as loud as the speaker | 31–44% | 4–7% |
| Many voices, 5 dB louder than the speaker (two of the three) | 33–77% | 10–12% |

Two of the speakers are well known, so the model may have met them in training; the third is not. In weaker noise the plain microphone was as good or better, so the app switches only when the voice hardly stands out. Captions then come about 1.5 seconds later. One answer took about 0.6 seconds on a GTX 1080. It has not been tried yet with a real phone, or with Sign-Speak's captions in real noise.

Requires an NVIDIA GPU. On Windows, first run `pip install torch --index-url https://download.pytorch.org/whl/cu126`. Then run `pip install -r requirements-lips.txt` and `python -m lips` (735 MB download). Restart the app.

Alibaba’s AV-MossFormer2 model and the ClearerVoice-Studio code in `lips/model` are licensed under Apache-2.0, as is MediaPipe’s face landmarker in `static/vision`.

## Not verified yet

The phone view was tested at phone size in a desktop browser, not yet on a real phone. Tested live only with AI-generated signing and AI-generated speech. No Deaf signer has tried it yet. Only ASL and English are supported.

## Tests

    pip install playwright
    python -m unittest discover -s tests

Run them while `python app.py` is running. They use the installed Google Chrome, without a window, and never call Sign-Speak.
