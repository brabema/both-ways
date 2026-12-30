"""Run with python tests/test_ui.py while app.py runs locally.
No API key, external network, real camera or microphone needed.
"""
from pathlib import Path
import base64
import os
import sys
import unittest
from playwright.sync_api import sync_playwright, expect

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from phone import svg
URL = "http://127.0.0.1:" + os.getenv("PORT", "8920")
FAKE = """
export class Live extends EventTarget {
  calls = [];
  watched = [];
  async watch(track){
    const previous = this.watched.at(-1);
    this.watched.push(track);
    window.watchTimes ??= [];
    watchTimes.push(performance.now());
    if (track === null) {
      this.atDone = previous.readyState;
      this.closing = new Promise(resolve => setTimeout(resolve,300));
      await this.closing;
      this.afterDelay = previous.readyState;
    }
  }
  emit(type,detail) {this.dispatchEvent(new CustomEvent(type,{detail}));}
  start(opts) {
    window.sessionStarts++; this.opts=opts; this.emit("state","connecting"); this.emit("state","ready");
  }
  hear(track){this.output=track; (this.swaps??=[]).push(!!track)}
  listen(on){this.listening=on}
  stop(){this.stopped=true;this.stopSaying()}
  startSigning(){this.startCount=(this.startCount||0)+1}
  stopSigning(){this.done=true}
  say(text,voice){
    if (!this.opts) { window.prompts.push(text); window.asking=true; this.prompt=true; }
    this.calls.push({text,voice});
    return new Promise(resolve=>this.finish=resolve);
  }
  stopSaying(){ if(this.prompt) window.asking=false; this.finish?.(false) }
}
"""


POSE = """
export function createPose() {
  let timer;
  return {
    observe(video, notify) {
      window.frame = notify;
      if (!window.manualFrames) timer = setInterval(() => notify({framed:true,started:true}),110);
      window.tracking = true;
    },
    reset() {},
    stop() { clearInterval(timer); window.tracking=false; },
    close() { this.stop(); }
  }
}
"""


class Interface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(channel="chrome", headless=True,
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.errors = []
        self.key = True
        self.clip = None
        self.fake = True
        self.lips = "off"
        self.pairing = {"url": "", "qr": ""}
        phone = self._testMethodName.startswith("test_phone")
        self.ctx = self.browser.new_context(has_touch=phone, is_mobile=phone,
                                            viewport={"width": 390, "height": 844} if phone else {"width": 1366, "height": 768},
                                            reduced_motion="reduce", service_workers="block")
        self.ctx.route("**/*", self.route)
        self.ctx.add_init_script("""
          window.mediaRequests = window.sessionStarts = 0;
          window.asking = false; window.prompts = [];
          const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia = opts => { window.mediaRequests++; return original(opts); };
        """)
        self.page = self.ctx.new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: self.errors.append(m.text) if "Content Security Policy" in m.text else None)
        self.go()

    def go(self):
        self.page.goto(URL + "/?test")
        self.assertTrue(self.page.evaluate("window.bothways !== undefined"))

    def route(self, route):
        url = route.request.url
        if not url.startswith(URL + "/") or route.request.method != "GET":
            self.errors.append("Blocked " + url)
            return route.abort()
        real_pose = self._testMethodName in ("test_phone_pose_clip", "test_pose_logic")
        if url == URL + "/pose.js":
            if self._testMethodName == "test_phone_no_vision":
                return route.abort()
            if real_pose:
                code = (HERE.parent / "static/pose.js").read_text(encoding="utf-8")
                code = code.replace("observer.notify(observer.state, data.cost);",
                    "window.records.push([performance.now(), data.cost, observer.state]); observer.notify(observer.state, data.cost);")
                return route.fulfill(content_type="text/javascript", body=code)
            return route.fulfill(content_type="text/javascript", body=POSE)
        if self.fake and url == URL + "/live.js":
            return route.fulfill(content_type="text/javascript", body=FAKE)
        if url == URL + "/api/status":
            return route.fulfill(json={"live": self.key, "sample_signer": bool(self.clip), "lips": self.lips})
        if url == URL + "/sample-signer.mp4" and not real_pose and self._testMethodName != "test_lip_face_worker":
            if self.clip is None:
                self.errors.append("Requested the missing clip")
                return route.abort()
            return route.fulfill(content_type="video/webm", body=self.clip)
        if url == URL + "/api/phone":
            return route.fulfill(json=self.pairing)
        return route.continue_()

    def tearDown(self):
        self.ctx.close()
        self.assertEqual(self.errors, [])

    def shot(self, name):
        self.page.screenshot(path=HERE / (name + ".png"))

    def emit(self, event, data):
        self.page.evaluate("([event,data]) => bothways.live.emit(event,data)", [event, data])

    def no_requests(self):
        self.assertEqual(self.page.evaluate("[mediaRequests, sessionStarts]"), [0, 0])
        self.assertEqual(self.errors, [])  # Includes any attempt to POST /api/session.

    def test_consent(self):
        p = self.page
        self.no_requests()
        p.click("#startLive")
        expect(p.locator("#consentTitle")).to_have_text("For the signer")
        expect(p.locator("#age")).to_contain_text("13")
        self.shot("consent-desktop-signer")
        p.click("#decline")
        expect(p.locator("#startLive")).to_be_focused()
        p.click("#startLive")
        p.keyboard.press("Escape")
        self.no_requests()
        p.click("#startLive")
        self.assertEqual(p.evaluate("prompts"), [])
        p.click("#agree")
        expect(p.locator("#consentTitle")).to_be_focused()
        self.assertTrue(p.evaluate("asking"))
        p.mouse.move(0,0)
        self.shot("consent-desktop-speaker")
        self.no_requests()
        p.click("#details")
        self.assertFalse(p.evaluate("asking"))
        expect(p.locator("#picture")).to_be_hidden()
        p.keyboard.press("Escape")
        p.click("#repeat")
        self.assertTrue(p.evaluate("asking && prompts.length === 2 && prompts[0] === prompts[1]"))
        p.click("#back")
        self.assertFalse(p.evaluate("asking"))
        p.click("#startLive")
        p.go_back()
        expect(p.locator("#consent")).to_be_hidden()
        self.no_requests()
        self.go()
        p.click("#startLive")
        expect(p.locator("#yes")).to_be_visible()
        self.no_requests()
        p.click("#yes")
        self.assertFalse(p.evaluate("asking"))
        expect(p.locator("#state")).to_have_text("Ready. Sign when you like.")
        self.assertEqual(p.evaluate("[mediaRequests, sessionStarts]"), [2, 1])
        self.emit("problem", "Try again.")
        p.click("#retry")
        expect(p.locator("#state")).to_have_text("Ready. Sign when you like.")
        self.assertEqual(p.evaluate("[prompts.length,sessionStarts]"), [1,2])
        p.click("#end")
        p.click("#startLive")
        expect(p.locator("#yes")).to_be_visible()
        self.assertEqual(p.evaluate("[mediaRequests, sessionStarts]"), [4, 2])
        p.click("#yes")
        p.click("#options")
        p.click("#withdraw")
        expect(p.locator("#startLive")).to_be_visible()
        self.go()
        p.click("#startLive")
        expect(p.locator("#agree")).to_be_visible()

    def test_phone_question_voice(self):
        # Exercise Live.say and stopSaying, intercepting speech before it leaves Chrome.
        p = self.page
        self.fake = False
        requests = []
        def speech(route):
            requests.append(route.request.post_data_json)
            route.fulfill(status=200 if len(requests)==1 else 502, body=b"fake audio")
        p.route(URL + "/api/speak", speech)
        p.add_init_script("""window.Audio = class {
            async play() { window.asking = true; document.body.dataset.playing="yes" }
            pause() { window.asking = false }
        }""")
        self.go()
        p.tap("#startLive")
        self.no_requests()
        self.assertEqual(requests, [])
        p.tap("#agree")
        expect(p.locator("body")).to_have_attribute("data-playing", "yes")
        expected = ("Hi, I'm Deaf. This phone turns your speech into text. It uses Sign-Speak, "
                    "a US service that may keep the audio and use it to train AI. Is that OK?")
        self.assertEqual(requests, [{"text":expected, "voice":"default-female"}])
        self.no_requests()
        p.tap("#details")
        self.assertFalse(p.evaluate("asking"))
        p.tap("#back")
        with p.expect_response(URL + "/api/speak"):
            p.tap("#repeat")
        expect(p.locator("#yes")).to_be_visible()
        expect(p.locator("#byText")).to_be_visible()
        self.no_requests()
        p.tap("#back")
        self.assertEqual(requests[0], requests[1])

    def test_storage_refused(self):
        p = self.page
        self.ctx.add_init_script("""Object.defineProperty(window, 'localStorage', {
            get() { throw new DOMException('Denied','SecurityError') }
        })""")
        self.go()
        self.start()
        p.click("#end")
        p.click("#startLive")
        expect(p.locator("#yes")).to_be_visible()
        self.go()
        p.click("#startLive")
        expect(p.locator("#agree")).to_be_visible()

    def test_phone_consent(self):
        p = self.page
        for width, height, theme in [(320,568,"light"), (390,844,"dark"), (844,390,"light")]:
            p.evaluate("localStorage.clear()")
            self.go()
            p.set_viewport_size(dict(width=width,height=height))
            p.emulate_media(color_scheme=theme)
            p.tap("#startLive")
            for role, choices in [("signer", ["#decline","#agree"]), ("speaker", ["#yes","#byText"])]:
                expect(p.locator("#consentTitle")).to_be_focused()
                self.no_requests()
                p.wait_for_timeout(250)
                colors = p.locator(".answers button:visible").evaluate_all("bs => bs.map(b => getComputedStyle(b).backgroundColor)")
                self.assertEqual(colors[0], colors[1])
                self.shot(f"consent-{width}-{role}")
                self.assertTrue(p.locator("#consent").evaluate("e => e.scrollHeight <= e.clientHeight+1"))
                for button in choices:
                    expect(p.locator(button)).to_be_in_viewport(ratio=1)
                if role=="signer":
                    p.tap("#agree")
                else:
                    self.assertIn("This phone turns your speech into text.", p.evaluate("prompts[0]"))
                    p.tap("#details")
                    expect(p.locator("#picture")).to_contain_text("stays on this phone")
                    self.assertFalse(p.evaluate("asking"))
                    p.tap("#back")
                    p.tap("#back")
        p.evaluate("localStorage.clear()")
        self.go()
        p.set_viewport_size(dict(width=320,height=568))
        p.evaluate("document.styleSheets[0].insertRule('html { font-size: 200% }')")
        p.tap("#startLive")
        for button in ["#agree","#byText"]:
            p.wait_for_timeout(250)
            self.assertTrue(p.locator("#consent").evaluate("e => e.scrollWidth <= e.clientWidth+1"))
            p.locator(button).scroll_into_view_if_needed()
            self.shot("consent-large-" + button[1:])
            self.no_requests()
            p.tap(button)
        expect(p.locator("#reply")).to_be_visible()
        self.emit("signed", dict(text="Could I see that one?",unsure=True))
        self.shot("typing-large")
        self.fit()

    def test_phone_fast_refusal(self):
        # On a 320 px screen Chrome can count Start and the next tap as a double tap.
        p = self.page
        p.set_viewport_size(dict(width=320,height=568))
        p.tap("#startLive")
        p.tap("#agree")
        p.dispatch_event("#yes","click",{"detail":2})
        self.no_requests()
        p.dispatch_event("#byText","click",{"detail":2})
        expect(p.locator("#reply")).to_be_visible()
        p.tap("#useSpeech")
        p.go_back()
        expect(p.locator("#consent")).to_be_hidden()
        self.assertEqual(p.evaluate("[asking,mediaRequests,sessionStarts]"),[False,0,1])

    def test_phone_typing(self):
        p = self.page
        self.cameras()
        p.tap("#startLive")
        p.tap("#agree")
        self.no_requests()
        p.tap("#byText")
        self.assertFalse(p.evaluate("asking"))
        expect(p.locator("#state")).to_have_text("They type")
        self.assertEqual(p.evaluate("[mediaRequests,sides.length,bothways.live.opts.stream.getTracks().length]"),[0,0,0])
        expect(p.locator("#flip")).to_be_hidden()
        p.fill("#reply", "The blue one is $12.")
        p.tap("#answer .primary")
        expect(p.locator("#current")).to_have_text("The blue one is $12.")
        self.assertEqual(p.evaluate("bothways.live.calls.length"), 0)
        p.wait_for_timeout(250)
        for w,h in [(320,568),(390,844),(844,390)]:
            p.set_viewport_size(dict(width=w,height=h))
            p.emulate_media(color_scheme="dark" if w==390 else "light")
            self.fit()
            self.shot(f"typing-{w}")
        p.tap("#counter")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Get ready",timeout=10000)
        expect(p.locator("#state")).to_have_text("Sign now")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("They type")
        self.assertEqual(p.evaluate("[sides, tracks[0].readyState, mediaRequests]"), [[["user",None]],"ended",0])
        p.evaluate("window.refused = 'user'")
        p.tap("#turn")
        expect(p.locator("#cameraNote")).to_contain_text("Camera unavailable")
        self.assertEqual(p.evaluate("sides.map(s=>s[0])"),["user","user"])
        p.evaluate("window.refused = null")
        self.emit("signed",dict(text="I'll take it."))
        self.assertEqual(p.evaluate("bothways.live.calls[0].text"),"I'll take it.")
        p.evaluate("bothways.live.finish(true)")
        self.emit("problem","Try again")
        p.tap("#retry")
        expect(p.locator("#state")).to_have_text("They type")
        p.tap("#useSpeech")
        p.tap("#byText")
        self.assertEqual(p.evaluate("[prompts.length,mediaRequests,sides.length]"),[2,0,2])
        p.tap("#useSpeech")
        p.wait_for_timeout(250)
        self.shot("speech-instead")
        p.tap("#yes")
        expect(p.locator("#state")).to_have_text("They speak")
        self.assertEqual(p.evaluate("[mediaRequests,sides.at(-1)[0]]"),[1,"environment"])
        p.tap("#end")

    def test_typing_private(self):
        p = self.page
        with p.expect_popup() as popup:
            p.click("#partner")
        partner = popup.value
        p.click("#startLive")
        p.click("#agree")
        p.click("#byText")
        p.fill("#reply","It comes in blue or green.")
        p.click("#answer .primary")
        expect(p.locator("#current")).to_have_text("It comes in blue or green.")
        expect(partner.locator("#partnerState")).to_contain_text("Type")
        expect(partner.locator("#own")).to_be_empty()
        self.assertEqual(p.evaluate("mediaRequests"),0)
        self.shot("typing-desktop")
        p.click("#sign")
        expect(p.locator("#state")).to_have_text("Sign now")
        p.click("#sign")
        expect(p.locator("#state")).to_have_text("Ready.")
        self.assertEqual(p.evaluate("mediaRequests"),1)
        p.click("#useSpeech")
        p.click("#yes")
        expect(partner.locator("#partnerState")).to_have_text("You can speak now")
        expect(partner.locator("#own")).to_be_empty()

    def begin(self):
        self.page.click("#startLive")
        self.page.click("#agree")
        self.page.click("#yes")

    def start(self):
        self.begin()
        expect(self.page.locator("#state")).to_have_text("Ready. Sign when you like.")
        self.assertTrue(self.page.evaluate("bothways.live.opts.handsFree"))

    def fit(self):
        dims = self.page.evaluate("""() => [document.documentElement.scrollWidth-innerWidth,
            document.documentElement.scrollHeight-innerHeight]""")
        self.assertEqual(dims, [0, 0])

    def check_contrast(self):
        # Check rendered text on solid backgrounds independently of axe's
        # incomplete results. Use the normal-text threshold for all sizes.
        failures = self.page.evaluate("""() => {
          function luminance(rgb) {
            const values = rgb.match(/[0-9.]+/g).map(n=>n/255);
            return [.2126,.7152,.0722].reduce((sum,w,i)=>{
              const v = values[i];
              return sum + w * (v <= .04045 ? v/12.92 : ((v+.055)/1.055)**2.4);
            },0);
          }
          const issues = [];
          for (const e of document.querySelectorAll('body *')) {
            if (!e.getClientRects().length || e.matches(':disabled,.sr') ||
                ![...e.childNodes].some(n=>n.nodeType===3 && n.textContent.trim())) continue;
            let parent=e;
            while (parent && getComputedStyle(parent).backgroundColor==='rgba(0, 0, 0, 0)')
              parent=parent.parentElement;
            const bg=luminance(getComputedStyle(parent).backgroundColor);
            const fg=luminance(getComputedStyle(e).color);
            const ratio=(Math.max(bg,fg)+.05)/(Math.min(bg,fg)+.05);
            if (ratio<4.5) issues.push([e.id || e.textContent.slice(0,30), ratio]);
          }
          return issues;
        }""")
        self.assertEqual(failures, [])

    def cameras(self):
        # Always use the local drawing, even when a private clip is installed.
        self.page.evaluate("""async () => {
          const image = document.querySelector('#scene');
          await image.decode();
          const canvas = document.createElement('canvas');
          canvas.width = 640; canvas.height = 480;
          const ctx = canvas.getContext('2d');
          const media = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          window.tracks = [];
          window.sides = [];
          navigator.mediaDevices.getUserMedia = async opts => {
            if (!opts.video) {
              if (window.noMicAccess) throw Error('No microphone');
              return media(opts);
            }
            const side = opts.video.facingMode?.ideal || opts.video.facingMode?.exact;
            sides.push([side, tracks.at(-1)?.readyState]);
            if (side && side === window.refused) throw Error('No camera');
            if (window.hold) await new Promise(resolve => window.resumeCamera = resolve);
            const stream = canvas.captureStream(30);
            const track = stream.getVideoTracks()[0];
            ctx.drawImage(image,0,0,640,480);
            tracks.push(track);
            track.getSettings = () => ({facingMode:side});
            const timer = setInterval(() => track.readyState === 'ended' ?
              clearInterval(timer) : ctx.drawImage(image,0,0,640,480), 60);
            return stream;
          };
        }""")

    def test_layout(self):
        p = self.page
        for w,h in [(1366,768),(1024,768),(390,844),(320,640)]:
            p.set_viewport_size(dict(width=w, height=h))
            self.shot(f"start-{w}")
        p.set_viewport_size(dict(width=1366,height=768))
        self.cameras()
        self.start()
        expect(p.locator("#preview")).to_have_js_property("videoWidth", 640)
        self.emit("heard", dict(id=1,text="Hi! Welcome to the bike shop.",final=True))
        self.emit("heard", dict(id=2,text="When would you like to bring it in?",final=False))
        self.emit("signed", dict(text="Tuesday afternoon, please.", unsure=True))
        self.emit("noisy",True)
        expect(p.locator("#noise")).to_contain_text("Move the microphone closer to them.")
        self.shot("desktop-noise")
        self.emit("noisy",False)
        for w,h in [(1366,768),(1024,768),(390,844),(320,640)]:
            p.set_viewport_size(dict(width=w,height=h))
            self.shot(f"review-{w}")
            self.fit()
            self.check_contrast()
        p.set_viewport_size(dict(width=1024,height=768))
        p.emulate_media(color_scheme="dark")
        p.click("#approve")
        self.shot("speaking-dark")
        self.emit("heard",dict(id=2,text=" ".join(["word"]*60),final=False))
        self.fit()
        self.shot("long")
        p.evaluate("document.styleSheets[0].insertRule('html { font-size: 200% }')")
        expect(p.locator("#quick")).to_be_visible()
        self.emit("heard",dict(id=3,text="How about Tuesday?",final=True))
        self.shot("text-200")
        self.fit()
        for locator in p.locator("button:visible,select:visible,input:visible").all():
            box = locator.bounding_box()
            self.assertGreaterEqual(box["height"],44)
            self.assertGreaterEqual(box["width"],44)

    @unittest.skipUnless((HERE.parent/"static/sample-signer.mp4").is_file(), "Optional generated signer clip absent")
    def test_phone_pose_clip(self):
        # Hold the boundary frames as a waiting signer. Play the entire clip at 1x.
        from statistics import mean, median
        p = self.page
        p.evaluate("""async () => {
          window.records = [];
          const v = window.signer = document.createElement('video');
          v.muted = v.playsInline = true;
          v.src = '/sample-signer.mp4';
          await new Promise(resolve => v.onloadeddata = resolve);
          await new Promise(resolve => { v.onseeked = resolve; v.currentTime = .01; });
          v.onended = () => window.atRest = performance.now();
          const canvas = document.createElement('canvas'), ctx = canvas.getContext('2d');
          canvas.width = v.videoWidth; canvas.height = v.videoHeight;
          setInterval(() => ctx.drawImage(v, 0, 0), 33);
          const gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia = opts => opts.video ? canvas.captureStream(30) : gum(opts);
        }""")
        self.begin()
        expect(p.locator("#turn")).to_be_enabled()
        p.tap("#turn")
        expect(p.locator("#count")).to_have_text("3", timeout=14000)
        self.assertEqual(p.evaluate("bothways.live.watched.length"), 0)
        expect(p.locator("#count")).to_have_text("2")
        expect(p.locator("#count")).to_have_text("1")
        expect(p.locator("#state")).to_have_text("Signing…")
        self.assertTrue(p.evaluate("records.some(r => r[2].framed)"))
        p.wait_for_timeout(1600)
        self.assertFalse(p.evaluate("records.some(r => r[0] > watchTimes[0] && r[2].started)"))
        p.evaluate("signer.play()")
        expect(p.locator("#handover")).to_be_visible(timeout=9000)
        self.assertTrue(p.evaluate("records.some(r=>r[0] > watchTimes[0] && r[2].started)"))
        self.assertTrue(p.evaluate("!!window.atRest"))
        delay, costs, span = p.evaluate("""() => [watchTimes[1]-atRest,records.map(r=>r[1]),
          records.at(-1)[0]-records[0][0]]""")
        print(f"Rest to watch(null) {delay:.0f} ms, frames {len(costs)}, {(len(costs)-1)*1000/span:.1f} fps, "
              f"CPU inference mean {mean(costs):.1f} ms, median {median(costs):.1f} ms, first {costs[0]:.1f} ms")
        self.assertGreater(delay, 750)
        self.assertLess(delay, 3500)
        expect(p.locator("#turn")).to_have_attribute("aria-disabled", "false")
        self.assertEqual(p.evaluate("bothways.live.afterDelay"), "live")
        self.assertTrue(p.evaluate("bothways.live.watched[0].readyState==='ended'"))
        p.tap("#end")

    def test_lip_windows(self):
        result = self.page.evaluate("""async () => {
          const {windows} = await import('/lips.js');
          let time=0, failed=0, ends=[], sizes=[], status=200, cost=500;
          performance.now=()=>time;
          window.fetch=async (url,{body})=>{
            if(url!=='/api/lips') throw Error();
            time+=cost;
            const size=body.length/(1280+112*112);
            sizes.push(size);
            return new Response(body.slice(0,size*1280), {status});
          };
          const make=()=>windows({postMessage:({end})=>ends.push(end/640)},()=>failed++);
          let queue=make(), frame=0;
          async function send(count) {
            for(let i=0;i<count;i++) await queue.push({end:++frame*640,pcm:new Int16Array(640),image:new Uint8Array(12544)});
          }
          await send(50);
          status=429; await send(14);
          status=200; await send(14);
          cost=1000; await send(42);
          const slow=failed;
          queue=make(); frame=0; status=503; await send(50);
          return [sizes,ends,slow,failed];
        }""")
        self.assertEqual(result, [[50,50,64,50,50,50,50],[50,78,92,106,120],1,2])

    def test_phone_lip_rules(self):
        self.lips = "ready"
        p = self.page
        p.route(URL+"/lips.js", lambda r: r.fulfill(content_type="text/javascript", body="""
          export function createLips({notify}) {
            window.hint = notify;
            notify("active",{});
            return {stop(){window.stops=(window.stops||0)+1}};
          }
        """))
        self.go()
        self.cameras()
        self.begin()
        expect(p.locator("#state")).to_have_text("They speak")
        self.emit("noisy",True)
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        p.evaluate("hint('lost')")
        expect(p.locator("#noise")).to_have_text("Keep their face in the picture.")
        self.assertFalse(p.evaluate("!!bothways.live.output"))
        p.evaluate("hint('active',{})")
        self.emit("noisy",False)
        p.evaluate("hint('quiet')")
        self.assertTrue(p.evaluate("!!bothways.live.output"))
        p.evaluate("const now=performance.now();performance.now=()=>now+20100")
        self.assertTrue(p.evaluate("!!bothways.live.output"))
        p.evaluate("hint('quiet')")
        expect(p.locator("#noise")).to_be_empty()
        self.assertFalse(p.evaluate("!!bothways.live.output"))
        self.emit("noisy",True)
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        p.evaluate("hint('failed')")
        expect(p.locator("#noise")).to_contain_text("Hold the phone closer")
        self.assertFalse(p.evaluate("!!bothways.live.output"))
        self.emit("heard",dict(id=1,text="Hello",final=True))
        self.assertEqual(p.evaluate("stops"),2)
        p.tap("#end")

    def test_phone_lip_large_text(self):
        self.lips = "ready"
        p = self.page
        self.go()
        p.set_viewport_size(dict(width=320,height=568))
        p.emulate_media(color_scheme="dark")
        p.evaluate("document.styleSheets[0].insertRule('html {font-size:200%}')")
        self.cameras()
        p.click("#startLive")
        p.click("#agree")
        self.assertTrue(p.locator("#consent").evaluate("e=>e.scrollWidth<=e.clientWidth"))
        p.locator("#yes").scroll_into_view_if_needed()
        self.shot("lip-large-consent")
        p.click("#yes")
        expect(p.locator("#state")).to_have_text("They speak")
        p.click("#options")
        p.locator("#lipMode").focus()
        self.shot("lip-large-options")
        self.assertTrue(p.locator("#settings").evaluate("e=>e.scrollWidth<=e.clientWidth"))
        self.assertGreaterEqual(p.locator("#lipMode").bounding_box()["height"],48)
        p.keyboard.press("Escape")
        self.fit()

    @unittest.skipUnless((HERE.parent/"static/sample-signer.mp4").is_file(), "Optional generated signer clip absent")
    def test_lip_face_worker(self):
        result = self.page.evaluate("""async () => {
          const v=document.createElement("video");
          v.src="/sample-signer.mp4";
          await new Promise(resolve=>v.onloadeddata=resolve);
          await new Promise(resolve=>{ v.onseeked=resolve; v.currentTime=.4; });
          const canvas=new OffscreenCanvas(320,Math.round(320*v.videoHeight/v.videoWidth));
          canvas.getContext("2d").drawImage(v,0,0,320,canvas.height);
          const worker=new Worker("/pose-worker.js?face");
          return new Promise(resolve=>{
            worker.onmessage=({data})=>{
              if(data==="ready") {
                const image=canvas.transferToImageBitmap();
                worker.postMessage({image,time:10},[image]);
              } else {
                worker.terminate();
                resolve(data.points?.[0]?.length || 0);
              }
            };
            setTimeout(()=>resolve(0),30000);
          });
        }""")
        self.assertGreaterEqual(result,468)

    def test_lip_live_mute(self):
        self.fake = False
        self.go()
        result = self.page.evaluate("""async () => {
          const live=bothways.live, media=await navigator.mediaDevices.getUserMedia({audio:true});
          const [mic]=media.getAudioTracks(), clean=mic.clone(), sender={replaceTrack(track){this.track=track}};
          window.RTCPeerConnection=class {
            iceGatheringState="complete";
            createDataChannel(){return {}}
            addTrack(t){if(t.kind==="audio"){sender.track=t;return sender}return {}}
            createOffer(){} setLocalDescription(){} addEventListener(){} close(){}
            localDescription={sdp:""};setRemoteDescription(){}
          };
          window.fetch=async url => url==="/api/session" ? Response.json({ice_servers:[]}) :
            new Response("",{status:201,headers:{Location:"/mock"}});
          window.Audio=class { play(){return Promise.resolve()} pause(){} };
          await live.start({stream:media});
          await live.hear(clean);
          const states=[sender.track===clean];
          live.listen(false);
          states.push(mic.enabled,clean.enabled);
          live.listen(true);
          states.push(mic.enabled,clean.enabled);
          const voice=live.say("Test");
          states.push(mic.enabled,clean.enabled);
          live.listen(false);
          live.stopSaying();
          await voice;
          await new Promise(r=>setTimeout(r,400));
          await live.hear(null);
          states.push(sender.track===mic,mic.enabled);
          live.listen(true);
          states.push(mic.enabled);
          await live.stop();
          mic.stop();clean.stop();
          return states;
        }""")
        self.assertEqual(result, [True,False,False,True,True,False,False,True,False,True])

    def test_lip_signal(self):
        results = self.page.evaluate("""async () => {
          const { Timeline, FRAME, DELAY } = await import('/lip-audio.js');
          const line = new Timeline(), input = new Int16Array(20 * 16000);
          let seed = 193, random = () => (seed = seed * 16807 % 2147483647) / 2147483647;
          for(let i=0;i<input.length;i++) input[i] = Math.floor(random()*65536)-32768;
          let next = 50, reply, errors = 0, replies = 0, late = 0;
          for(let f=0; f<500+DELAY/FRAME; f++) {
            if(reply && f>=reply.at) {
              line.patch(reply);
              replies++;
              reply = null;
            }
            if(f>=next && !reply && f<=500) {
              const end=f*FRAME, count=Math.min(75, 50+f-next), delay=Math.floor(random()*35);
              if(delay>26) late++;
              reply={at:f+delay, end, pcm:input.slice(end-count*FRAME,end)};
              next=f+15;
            }
            const raw = Float32Array.from(input.subarray(f*FRAME,(f+1)*FRAME), v=>v/32768);
            const out = new Float32Array(FRAME);
            line.process(raw, out);
            for(let i=0;i<FRAME;i++)
              if(out[i]*32768 !== (input[f*FRAME+i-DELAY] || 0)) errors++;
          }
          // Check a changed answer too, so a plain passthrough cannot pass.
          const t = new Timeline(), end=50*FRAME;
          t.process(new Float32Array(end),new Float32Array(end));
          t.patch({end,pcm:new Int16Array(end).fill(16384)});
          t.patch({end:end+15*FRAME,pcm:new Int16Array(end).fill(-16384)});
          return [errors,replies,late,...[30*FRAME,40*FRAME-81,50*FRAME,55*FRAME].map(n=>t.ring[n])];
        }""")
        self.assertEqual(results[0], 0)
        self.assertGreater(results[1], 12)
        self.assertGreater(results[2], 0)
        self.assertEqual(results[3:], [.5, 0, -.5, 0])

    def test_lip_crop(self):
        result = self.page.evaluate("""async () => {
          const {mouth,crop,follow}=await import('/lips.js');
          const points=[];
          for (const i of [33,133,362,263]) points[i]={x:.3,y:.1};
          points[13]={x:.45,y:.48}; points[14]={x:.45,y:.52};
          const box=mouth(points,200,100), other={x:300,y:0,side:180};
          const c=new OffscreenCanvas(112,112).getContext('2d');
          c.fillStyle='red';c.fillRect(0,0,56,112);
          c.fillStyle='lime';c.fillRect(56,0,56,112);
          const dst=new OffscreenCanvas(112,112).getContext('2d');
          const grey=crop(dst,c.canvas,{x:-10,y:0,side:112});
          const slightly={...box,x:box.x+10};
          return [box,grey[0],grey[20],grey[90],follow([other,box]).side,
                  follow([other,slightly],box,100).x,!!follow([other],box,110)];
        }""")
        self.assertAlmostEqual(result[0]["side"], 102.5)
        self.assertAlmostEqual(result[0]["x"], 38.75)
        self.assertAlmostEqual(result[0]["y"], 50-.555*102.5)
        self.assertEqual(result[1:5], [110,76,150,180])
        self.assertTrue(38.75 < result[5] < 48.75)
        self.assertFalse(result[6])

    def test_phone_lips(self):
        self.lips = "ready"
        p = self.page
        self.go()
        self.cameras()
        requests = []
        def echo(route):
            data = route.request.post_data_buffer
            count, remainder = divmod(len(data), 1280 + 112*112)
            self.assertEqual(remainder, 0)
            self.assertTrue(50 <= count <= 75)
            self.assertGreater(len(set(data[1280*count:])), 8)
            requests.append(count)
            route.fulfill(body=data[:1280*count],content_type="application/octet-stream")
        p.route(URL+"/api/lips",echo)
        self.ctx.route("**/pose-worker.js?face", lambda r: r.fulfill(content_type="text/javascript", body="""
          postMessage("ready");
          onmessage=({data:{image,time}})=>{
            image.close();
            const p=Array(478).fill({x:.5,y:.28});
            p[13]=p[14]={x:.5,y:.56};
            postMessage({points:[p],time});
          };
        """))
        p.click("#startLive")
        expect(p.locator("#picture")).to_contain_text("mouth pictures")
        p.click("#agree")
        self.assertIn("mouth pictures",p.evaluate("prompts[0]"))
        self.no_requests()
        for w,h in [(390,844),(320,568),(844,390)]:
            p.set_viewport_size(dict(width=w,height=h))
            p.emulate_media(color_scheme="dark" if w==320 else "light")
            self.shot(f"lip-question-{w}")
        p.click("#details")
        expect(p.locator("#picture")).to_contain_text("Sign-Speak gets your voice, never your picture")
        p.click("#back")
        p.click("#yes")
        expect(p.locator("#state")).to_have_text("They speak")
        self.assertFalse(p.evaluate("!!bothways.live.swaps"))
        self.emit("noisy",True)
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        self.assertTrue(p.evaluate("bothways.live.output.kind==='audio'"))
        with p.expect_response(URL+"/api/lips",timeout=6000):
            pass
        self.assertEqual(requests[0],50)
        p.evaluate("document.querySelector('#preview').pause()")
        expect(p.locator("#noise")).to_have_text("Keep their face in the picture.")
        self.assertFalse(p.evaluate("!!bothways.live.output"))
        p.evaluate("document.querySelector('#preview').play()")
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        self.emit("heard",dict(id=1,text="When would you like to bring it in?",final=False))
        self.phone_views("lips")
        p.tap("#options")
        expect(p.locator("#lipMode")).to_have_value("auto")
        p.tap("#mute")
        self.assertTrue(p.evaluate("!bothways.live.output && !bothways.live.opts.stream.getAudioTracks()[0].enabled"))
        before=len(requests)
        p.wait_for_timeout(800)
        self.assertEqual(len(requests),before)
        p.tap("#mute")
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        p.select_option("#lipMode","off")
        expect(p.locator("#noise")).to_contain_text("Hold the phone closer")
        self.emit("noisy",False)
        p.select_option("#lipMode","always")
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        p.tap("#options")
        p.tap("#turn")
        expect(p.locator("#turn")).to_have_text("Cancel")
        self.assertFalse(p.evaluate("!!bothways.live.output"))
        p.tap("#turn")
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        self.emit("signed",dict(text="Please wait."))
        self.assertFalse(p.evaluate("!!bothways.live.output"))
        p.evaluate("bothways.live.finish(true)")
        expect(p.locator("#noise")).to_contain_text("Reading lips")
        p.tap("#end")
        expect(p.locator("#lipLabel")).to_be_hidden()
        self.assertFalse(p.evaluate("!!bothways.live.output"))

    def test_phone_lips_unavailable(self):
        p = self.page
        self.lips = "loading"
        self.go()
        self.cameras()
        p.click("#startLive")
        self.lips = "ready"
        p.click("#agree")
        self.assertNotIn("mouth",p.evaluate("prompts[0]"))
        p.click("#details")
        expect(p.locator("#picture")).to_contain_text("stays on this phone")
        p.click("#back")
        p.click("#yes")
        expect(p.locator("#state")).to_have_text("They speak")
        self.emit("noisy",True)
        p.tap("#options")
        expect(p.locator("#lipLabel")).to_be_hidden()
        expect(p.locator("#noise")).to_contain_text("Hold the phone closer")
        self.assertFalse(p.evaluate("!!bothways.live.swaps"))
        p.tap("#end")
        self.go()
        p.click("#startLive")
        p.click("#byText")
        p.tap("#options")
        expect(p.locator("#lipLabel")).to_be_hidden()
        self.assertEqual(p.evaluate("mediaRequests"),0)

    def test_pose_logic(self):
        results = self.page.evaluate("""async () => {
          const {step} = await import('/pose.js');
          let s, points = [];
          function put(i,x,y) { points[i]={x,y,visibility:1}; }
          function tick(t, pose=points) { return s=step(s,pose,t) }
          put(0,.5,.26); put(11,.68,.5); put(12,.32,.5);
          put(15,.66,.91); put(16,.34,.93);
          tick(0);
          const framing=[tick(699).framed,tick(700).framed,tick(720,[]).framed,
                         tick(850).framed,tick(1550).framed];
          put(15,.01,.51);
          const hints=[tick(1600).hint,tick(2199).hint,tick(2200).hint];
          put(15,.5,.52);
          hints.push(tick(2300).hint,tick(2900).hint);
          put(15,.99,.52);
          tick(3000); hints.push(tick(3700).hint);
          tick(3800,[]); hints.push(tick(4450,[]).hint);
          put(0,.5,.03);tick(4500);hints.push(tick(5100).hint);
          put(0,.5,.26); put(15,.48,.54); s=null;
          tick(0); tick(110); const waiting=tick(1800).started;
          put(15,.53,.42);tick(1900);put(15,.64,.48);
          const active=tick(2000).started;
          const before=tick(3150).resting;
          put(16,.45,.54);tick(3200); put(16,.44,.92);put(15,.56,.95);
          const after = tick(4600).resting;
          s=null;
          for(let i=0;i<30;i++) { put(15,.25+.012*i,.48); tick(5000+i*110); }
          return {framing,hints,waiting,active,before,after,slow:s.started && !s.resting};
        }""")
        self.assertEqual(results["framing"], [False,True,False,False,True])
        self.assertEqual(results["hints"],["","","left","left","","right","missing","back"])
        self.assertFalse(results["waiting"] or results["before"])
        self.assertTrue(results["active"] and results["after"] and results["slow"])

    def phone_views(self, step):
        p = self.page
        for w,h in [(390,844),(320,568),(844,390)]:
            p.set_viewport_size(dict(width=w,height=h))
            for theme in ["light","dark"]:
                p.emulate_media(color_scheme=theme)
                self.shot(f"flow-{step}-{w}-{theme}")
                self.fit()
                for target in p.locator("button:visible").all():
                    box = target.bounding_box()
                    self.assertGreaterEqual(min(box["height"],box["width"]),48,target.text_content())

    def test_phone_handoff(self):
        p = self.page
        self.cameras()
        p.evaluate("window.manualFrames=true")
        self.begin()
        expect(p.locator("#held")).to_have_attribute("aria-pressed","true")
        expect(p.locator("#state")).to_have_text("They speak")
        self.emit("heard",dict(id=1,text="How can I help?",final=True))
        self.phone_views("listen")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Get ready")
        self.assertEqual(p.evaluate("sides[1]"),["environment","ended"])
        self.assertEqual(p.evaluate("bothways.live.calls[0].text"),p.inner_text("#cue"))
        self.assertFalse(p.evaluate("bothways.live.opts.stream.getAudioTracks()[0].enabled"))
        self.phone_views("hold")
        p.evaluate("frame({framed:true})")
        expect(p.locator("#count")).to_have_text("3")
        p.evaluate("frame({framed:false})")
        expect(p.locator("#count")).to_be_empty()
        self.assertEqual(p.evaluate("bothways.live.watched.length"),0)
        p.evaluate("frame({framed:true})")
        self.phone_views("count")
        p.wait_for_timeout(3100)
        p.evaluate("frame({framed:true})")
        expect(p.locator("#state")).to_have_text("Signing…")
        self.assertEqual(p.evaluate("bothways.live.calls.length"),1)
        self.phone_views("nod")
        p.evaluate("frame({started:true})")
        expect(p.locator("#cue")).to_have_text("Keep my hands in view.")
        p.evaluate("frame({started:true,hint:'left'})")
        expect(p.locator("#cue")).to_have_text("Move the phone left.")
        self.phone_views("hint")
        p.evaluate("frame({started:true,resting:true})")
        expect(p.locator("#turn")).to_be_enabled()
        self.phone_views("translating")
        self.emit("working",False)
        self.emit("signed",dict(text="Could you fix my bike today?"))
        expect(p.locator("#translation")).to_have_text("Could you fix my bike today?")
        self.phone_views("translated")
        p.evaluate("bothways.live.finish(true)")
        self.emit("heard",dict(id=2,text="Yes, by five.",final=False))
        expect(p.locator("#giveBack")).to_have_text("Please give the phone back.")
        self.assertTrue(p.evaluate("bothways.live.listening"))
        self.assertTrue(p.evaluate("bothways.live.opts.stream.getAudioTracks()[0].enabled"))
        self.phone_views("return")
        p.tap("#turn")
        expect(p.locator("#current")).to_have_text("Yes, by five.")
        p.tap("#correct")
        expect(p.locator("#history del")).to_have_text("Could you fix my bike today?")
        p.evaluate("bothways.live.finish(true)")
        p.tap("#counter")
        p.tap("#end")
        self.go()
        self.cameras()
        p.evaluate("window.manualFrames=true")
        p.tap("#startLive")
        p.tap("#yes")
        expect(p.locator("#counter")).to_have_attribute("aria-pressed","true")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Get ready")
        self.assertEqual(p.evaluate("sides[1][0]"),"user")
        self.assertEqual(p.evaluate("bothways.live.calls.length"),0)
        self.phone_views("stand")
        p.tap("#turn")
        self.assertEqual(p.evaluate("bothways.live.watched.length"),0)
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Get ready")
        p.evaluate("frame({framed:true})")
        self.phone_views("counter-count")
        p.wait_for_timeout(3100)
        p.evaluate("frame({framed:true})")
        expect(p.locator("#state")).to_have_text("Sign now")
        p.evaluate("frame({started:true})")
        self.phone_views("counter-sign")
        p.evaluate("frame({started:true,resting:true})")
        expect(p.locator("#state")).to_have_text("They speak")
        expect(p.locator("#handover")).to_be_hidden()

    def test_phone_big_guidance(self):
        p = self.page
        self.cameras()
        p.evaluate("window.manualFrames=true;document.styleSheets[0].insertRule('html {font-size:200%}')")
        self.begin()
        expect(p.locator("#turn")).to_be_enabled()
        self.emit("heard",dict(id=1,text="How can I help?",final=True))
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Get ready")
        for stage in ["hold","count"]:
            if stage == "count":
                p.evaluate("frame({framed:true})")
            for w,h in [(320,568),(390,844),(844,390)]:
                p.set_viewport_size(dict(width=w,height=h))
                self.fit()
                self.shot(f"guide-lg-{stage}{w}")
                self.assertTrue(p.locator(".transcript").evaluate(
                    "e=>e.clientHeight+1>=parseFloat(getComputedStyle(e).lineHeight)"))
                self.assertTrue(p.locator("#guide").evaluate(
                    "e=>e.scrollHeight<=e.clientHeight+1 && e.scrollWidth<=e.clientWidth+1"))
        p.tap("#end")
        self.assertEqual(p.evaluate("bothways.live.watched.length"),0)
        self.assertFalse(p.evaluate("tracking"))

    def test_phone_private_handoff(self):
        p = self.page
        self.cameras()
        self.begin()
        for review in (True,False):
            p.tap("#options")
            p.locator("#check").set_checked(review)
            p.keyboard.press("Escape")
            p.tap("#turn")
            expect(p.locator("#state")).to_have_text("Signing…")
            p.tap("#turn")
            if review:
                expect(p.locator("#giveBack")).to_contain_text("give the phone back")
            self.emit("working", False)
            self.emit("signed",dict(text="Private sentence", unsure=not review))
            expect(p.locator("#handover")).to_be_visible()
            expect(p.locator("#translation")).to_be_empty()
            self.assertNotIn("Private sentence",p.locator("body").inner_text())
            if review:
                self.emit("problem","The connection was lost. Start again.")
                expect(p.locator("#retry")).to_be_focused()
                p.tap("#retry")
                expect(p.locator("#state")).to_have_text("Hand it back")
                self.assertNotIn("Private sentence",p.locator("body").inner_text())
            p.tap("#turn")
            expect(p.locator("#history .last")).to_have_text("Private sentence")
            expect(p.locator("#approve")).to_be_focused()
            p.tap("#approve")
            p.evaluate("bothways.live.finish(true)")

    def test_phone_no_vision(self):
        p = self.page
        self.cameras()
        self.begin()
        p.tap("#counter")
        p.tap("#turn")
        expect(p.locator("#count")).to_have_text("5")
        expect(p.locator("#count")).to_have_text("1")
        self.assertEqual(p.evaluate("bothways.live.watched.length"),0)
        expect(p.locator("#state")).to_have_text("Sign now")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("They speak")

    def test_phone_limits(self):
        p = self.page
        p.clock.install()
        self.cameras()
        p.evaluate("window.manualFrames=true")
        self.begin()
        p.tap("#counter")
        for started in (False,True):
            p.tap("#turn")
            expect(p.locator("#state")).to_have_text("Get ready")
            p.evaluate("frame({framed:true})")
            p.clock.fast_forward(3200)
            p.evaluate("frame({framed:true})")
            expect(p.locator("#state")).to_have_text("Sign now")
            if started:
                p.evaluate("frame({started:true})")
                p.clock.fast_forward(44000)
                expect(p.locator("#state")).to_have_text("Sign now")
                p.clock.fast_forward(1200)
                self.assertTrue(p.evaluate("bothways.live.watched.at(-1)===null"))
            else:
                p.clock.fast_forward(12100)
                expect(p.locator("#problem")).to_contain_text("No signing seen")
                self.emit("signed",dict(text="Discard this"))
                self.assertEqual(p.evaluate("bothways.live.calls.length"),0)
                p.tap("#retry")
                expect(p.locator("#state")).to_have_text("They speak")

    def test_phone_layout(self):
        p = self.page
        self.cameras()
        self.shot("phone-start")
        expect(p.locator("#videoChoice")).to_be_hidden()
        self.begin()
        expect(p.get_by_role("heading", level=1)).to_have_count(1)
        expect(p.locator("#state")).to_have_text("They speak")
        self.assertIs(p.evaluate("bothways.live.opts.handsFree"), False)
        self.assertEqual(p.evaluate("bothways.live.opts.stream.getTracks().map(t=>t.kind)"), ["audio"])
        p.evaluate("window.micTrack = bothways.live.opts.stream.getAudioTracks()[0]")
        self.assertEqual(p.evaluate("sides[0][0]"), "environment")
        self.emit("heard",dict(id=1,text="When would you like to bring it in?",final=False))
        self.shot("phone-listen")
        p.tap("#zoom")
        expect(p.locator("#zoom")).to_have_text("1×")
        expect(p.locator("#preview")).to_have_css("scale", "2")
        p.wait_for_timeout(250)
        self.shot("phone-zoom")
        p.tap("#zoom")
        p.tap("#counter")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Get ready",timeout=10000)
        expect(p.locator("#state")).to_have_text("Sign now")
        self.assertTrue(p.evaluate("bothways.live.watched[0] === tracks[1]"))
        self.assertEqual(p.evaluate("sides[1]"), ["user","ended"])
        expect(p.locator("#zoom")).to_be_hidden()
        sizes = [(320,568),(390,844),(430,932),(844,390)]
        for w,h in sizes:
            p.set_viewport_size(dict(width=w,height=h))
            p.emulate_media(color_scheme="dark" if w in [390,844] else "light")
            self.fit()
            self.shot(f"phone-sign-{w}")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("They speak")
        self.assertEqual(p.evaluate("sides[2]"), ["environment","ended"])
        self.assertEqual(p.evaluate("[bothways.live.atDone, bothways.live.afterDelay, tracks[1].readyState]"),
                         ["live", "live", "ended"])
        self.assertTrue(p.evaluate("!bothways.live.startCount && !bothways.live.done"))
        self.assertTrue(p.evaluate("bothways.live.watched[1] === null && micTrack.readyState === 'live' && micTrack === bothways.live.opts.stream.getAudioTracks()[0]"))
        self.emit("working",True)
        expect(p.locator("#state")).to_have_text("Translating…")
        self.emit("working",False)
        self.emit("signed",dict(text="Tuesday afternoon, please.",unsure=True))
        self.emit("noisy",True)
        expect(p.locator("#noise")).to_have_text("It's loud here. Hold the phone closer to them.")
        self.emit("heard",dict(id=2,text=" ".join(["We can repair your bike on Wednesday morning if that works."]*6),final=False))
        for w,h in sizes:
            p.set_viewport_size(dict(width=w,height=h))
            p.emulate_media(color_scheme="light" if w in [390,844] else "dark")
            self.shot(f"phone-review-{w}")
            self.fit()
            self.check_contrast()
            expect(p.locator("#correct")).to_be_in_viewport(ratio=1)
            self.assertTrue(p.locator(".transcript").evaluate("e => e.clientHeight >= 32 && Math.abs(e.scrollHeight-e.scrollTop-e.clientHeight)<2"))
            for button in p.locator("button:visible").all():
                box = button.bounding_box()
                self.assertGreaterEqual(min(box["height"],box["width"]),48,button.text_content())
        p.evaluate("document.styleSheets[0].insertRule('html { font-size: 200% }')")
        for w,h in [(320,568),(844,390),(390,844)]:
            p.set_viewport_size(dict(width=w,height=h))
            self.shot(f"phone-large-{w}" if w!=390 else "phone-large")
            self.fit()
            self.assertTrue(p.locator(".transcript").evaluate("e => e.clientHeight+1>=parseFloat(getComputedStyle(e).lineHeight)"))
            self.assertTrue(p.locator("#turn").evaluate("e => e.scrollWidth <= e.clientWidth"))
        p.set_viewport_size(dict(width=568,height=320))
        self.fit()
        self.assertTrue(p.locator(".transcript").evaluate("e => e.clientHeight+1>=parseFloat(getComputedStyle(e).lineHeight)"))
        p.set_viewport_size(dict(width=390,height=844))
        p.tap("#approve")
        expect(p.locator("#state")).to_have_text("Speaking…")
        p.tap("#correct")
        expect(p.locator("#history del")).to_have_text("Tuesday afternoon, please.")
        self.emit("noisy",False)
        expect(p.locator("#noise")).to_be_empty()
        p.tap("#end")

    def test_phone_end_during_done(self):
        p = self.page
        self.cameras()
        self.begin()
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Signing…")
        # Both clicks in one task guarantee End happens inside the last 300 ms.
        state = p.evaluate("""() => {
          document.querySelector('#turn').click();
          const state = [document.querySelector('#state').textContent, tracks[1].readyState];
          document.querySelector('#end').click();
          return state;
        }""")
        self.assertEqual(state, ["Switching…", "live"])
        self.assertTrue(p.evaluate("bothways.live.stopped && tracks[1].readyState === 'ended'"))
        p.evaluate("bothways.live.closing")
        self.assertEqual(p.evaluate("bothways.live.afterDelay"), "ended")
        self.assertEqual(p.evaluate("sides.length"), 2)
        expect(p.locator("#startLive")).to_be_visible()

    def test_phone_early_translation(self):
        p = self.page
        self.cameras()
        self.begin()
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Signing…")
        self.emit("signed", dict(text="I need a new tire."))
        self.assertEqual(p.evaluate("bothways.live.calls.length"), 1)  # Only the handoff instruction.
        p.tap("#turn")
        expect(p.locator("#translation")).to_have_text("I need a new tire.")
        p.tap("#turn")
        expect(p.locator("#correct")).to_be_visible()
        expect(p.locator("#state")).to_have_text("Speaking…")
        self.assertEqual(p.evaluate("bothways.live.calls[1].text"), "I need a new tire.")
        p.tap("#correct")
        expect(p.locator("del")).to_have_text("I need a new tire.")
        p.evaluate("bothways.live.finish(true)")
        p.tap("#quick")
        p.tap("#phrases button:nth-child(2)")
        self.assertEqual(p.evaluate("bothways.live.calls.at(-1).text"), "Please slow down.")
        p.tap("#end")

    def test_phone_switching(self):
        p = self.page
        self.cameras()
        p.evaluate("""() => {
          window.locks = [];
          Object.defineProperty(navigator,'wakeLock',{value:{async request(type) {
            const lock = {type, released:false, async release(){ this.released=true }};
            locks.push(lock);
            return lock;
          }}});
        }""")
        self.begin()
        expect(p.locator("#turn")).to_be_enabled()
        self.assertEqual(p.evaluate("locks[0].type"), "screen")
        p.evaluate("() => { locks[0].release(); document.dispatchEvent(new Event('visibilitychange')) }")
        self.assertEqual(p.evaluate("locks.length"),2)
        p.tap("#flip")
        expect(p.locator("#turn")).to_be_enabled()
        self.assertEqual(p.evaluate("sides.at(-1)"), ["user","ended"])
        self.assertEqual(p.evaluate("bothways.live.watched.length"),0)
        p.tap("#counter")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Get ready")
        p.tap("#flip")
        expect(p.locator("#turn")).to_be_enabled()
        self.assertEqual(p.evaluate("sides.at(-1)"), ["environment","ended"])
        p.tap("#turn")
        expect(p.locator("#turn")).to_be_enabled()
        self.assertEqual(p.evaluate("sides.at(-1)[0]"), "user")
        p.tap("#turn")
        expect(p.locator("#turn")).to_be_enabled()
        self.assertEqual(p.evaluate("sides.at(-1)[0]"), "environment")
        p.tap("#turn")
        expect(p.locator("#turn")).to_be_enabled()
        count = p.evaluate("bothways.live.watched.length")
        p.evaluate("""() => {
          window.hold = true;
          const button = document.querySelector('#turn');
          button.click(); button.click(); document.querySelector('#flip').click();
        }""")
        expect(p.locator("#state")).to_have_text("Switching…")
        self.assertEqual(p.evaluate("sides.length"),8)
        p.tap("#end")
        p.evaluate("resumeCamera()")
        self.assertTrue(p.evaluate("tracks.length===8 && tracks.every(t=>t.readyState==='ended')"))
        self.assertTrue(p.evaluate("bothways.live.stopped && locks[1].released"))
        self.assertEqual(p.evaluate("bothways.live.watched.length"),count)
        expect(p.locator("#startLive")).to_be_visible()

    def test_phone_fallback(self):
        p = self.page
        self.cameras()
        p.evaluate("() => { window.noMicAccess = true; window.refused = 'user' }")
        self.begin()
        expect(p.locator("#noMic")).to_be_visible()
        self.assertEqual(p.evaluate("bothways.live.opts.stream.getTracks().length"),0)
        p.tap("#counter")
        p.tap("#turn")
        expect(p.locator("#cameraNote")).to_contain_text("Camera unavailable")
        self.assertEqual(p.evaluate("bothways.live.watched.length"),0)
        p.tap("#held")
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("Signing…")
        self.assertEqual(p.evaluate("sides.map(([side])=>side)"), ["environment","user","environment"])
        self.assertTrue(p.evaluate("bothways.live.watched[0] === tracks.at(-1)"))
        p.tap("#turn")
        self.emit("working",False)
        p.tap("#turn")
        expect(p.locator("#state")).to_have_text("No mic")
        p.tap("#options")
        expect(p.locator("#partner")).to_be_hidden()
        expect(p.locator("#manual")).to_be_hidden()
        expect(p.locator("#mute")).to_be_hidden()
        p.check("#check")
        self.shot("phone-options")
        p.keyboard.press("Escape")
        p.tap("#type")
        p.fill("#message", "Could you write that down?")
        p.tap("#send")
        self.assertEqual(p.evaluate("bothways.live.calls.at(-1).text"), "Could you write that down?")
        p.tap("#end")
        expect(p.locator("#mute")).to_be_hidden()

    def test_phone_sample(self):
        p = self.page
        p.set_viewport_size(dict(width=320,height=568))
        p.clock.install()
        p.evaluate("() => {navigator.mediaDevices.getUserMedia = () => { throw Error('Unexpected') }}")
        p.tap("#sample")
        p.clock.run_for(5200)
        expect(p.locator("#cue")).to_contain_text("Hold the phone up")
        p.clock.run_for(4400)
        expect(p.locator("#turn")).to_have_text("Done")
        expect(p.locator("#scene")).to_be_visible()
        self.shot("phone-sample-sign")
        self.fit()
        p.clock.run_for(5300)
        expect(p.locator("#translation")).to_contain_text("tune-up")
        p.clock.run_for(19900)
        expect(p.locator("#turn")).to_have_text("Sign")
        self.shot("phone-sample-correction")
        self.fit()
        p.tap("#end")

    def test_qr(self):
        p = self.page
        p.click("#phoneChoice")
        expect(p.locator("#phoneHelp")).to_contain_text("python app.py --phone")
        expect(p.locator("#qr")).to_be_hidden()
        p.click("#closePhone")
        p.emulate_media(color_scheme="dark")
        address = "https://example.test:8921/?code=test"
        self.pairing = {"url":address, "qr":svg(address)}
        p.click("#phoneChoice")
        expect(p.locator("#address")).to_have_text(self.pairing["url"])
        self.assertTrue(p.locator("#qr").evaluate("e=> e.src.startsWith('data:image/svg+xml') && e.naturalWidth>0 && e.width>=220 && getComputedStyle(e).backgroundColor==='rgb(255, 255, 255)'"))
        expect(p.locator("#pairing li")).to_have_count(3)
        self.shot("phone-qr")

    def test_no_hook_offline(self):
        self.fake = False
        p = self.page
        p.goto(URL)
        self.assertFalse(p.evaluate("'bothways' in window"))
        p.evaluate("""() => {
          navigator.mediaDevices.getUserMedia = () => { throw Error('Unexpected media request') };
          window.speechSynthesis.speak = () => { throw Error('Unexpected sound') };
        }""")
        self.ctx.set_offline(True)
        p.click("#sample")
        expect(p.locator("#current")).to_contain_text("Hi!")
        expect(p.locator("#demo")).to_contain_text("Nothing is being translated.")
        p.click("#end")


    def test_control_and_partner(self):
        p = self.page
        with p.expect_popup() as popup:
            p.click("#partner")
        partner = popup.value
        expect(partner.get_by_role("heading", level=1)).to_have_count(1)
        expect(partner.locator("#partnerState")).to_have_text("Open the conversation first")
        self.assertFalse(partner.evaluate("'bothways' in window"))
        self.start()
        expect(partner.locator("#partnerState")).to_have_text("You can speak now")
        self.emit("heard", dict(id="1", text="What can", final=False))
        pos = p.locator("#current").bounding_box()
        self.emit("heard", dict(id="1", text="What can I do for you?", final=True))
        self.assertEqual(p.locator("#current").bounding_box()["y"], pos["y"])
        expect(partner.locator("#own")).to_have_text("What can I do for you?")
        self.emit("signing", True)
        expect(partner.locator("#partnerState")).to_have_text("They are signing. Please wait.")
        expect(p.locator("#current")).to_have_text("What can I do for you?")
        self.emit("signing", False)
        self.emit("working", True)
        expect(p.locator("#state")).to_have_text("Translating…")
        self.emit("working", False)
        p.select_option("#voice", "default-male")
        self.emit("signed", dict(text="Thursday afternoon."))
        self.emit("signed", dict(text="Tuesday afternoon, please."))
        expect(p.locator("#history .last")).to_have_text("Thursday afternoon.")
        expect(partner.locator("#partnerState")).to_have_text("Speaking for them…")
        p.click("#correct")
        expect(partner.locator("del")).to_have_text("Thursday afternoon.")
        calls = p.evaluate("bothways.live.calls")
        self.assertEqual(calls[0]["voice"], "default-male")
        self.assertEqual(calls[1]["text"], "Sorry, that was mistranslated. One moment, please.")
        p.evaluate("bothways.live.finish(true)")
        expect(partner.locator("#history .last")).to_have_text("Tuesday afternoon, please.")
        partner.screenshot(path=HERE / "partner.png")
        p.evaluate("bothways.live.finish(true)")
        self.emit("signed", dict(text="Private draft", unsure=True))
        expect(p.locator("#speech")).to_have_text("Not sure about this one")
        expect(partner.locator("#history")).not_to_contain_text("Private draft")
        self.assertEqual(p.evaluate("bothways.live.calls.length"), 3)
        p.click("#approve")
        expect(partner.locator("#history")).to_contain_text("Private draft")
        p.evaluate("bothways.live.finish(true)")
        p.check("#check")
        self.emit("signed", dict(text="Another draft"))
        expect(p.locator("#approve")).to_be_visible()
        p.click("#correct")
        expect(p.locator("#history .last del")).to_have_text("Another draft")
        expect(partner.locator("#history")).not_to_contain_text("Another draft")
        self.assertEqual(p.evaluate("bothways.live.calls.at(-1).text"), calls[1]["text"])
        p.evaluate("bothways.live.finish(true)")
        p.click("#type")
        p.fill("#message", "<em>Tuesday</em>")
        p.keyboard.press("Enter")
        expect(p.locator("#history .last")).to_have_text("<em>Tuesday</em>")
        self.assertEqual(p.locator("#history em").count(), 0)
        p.click("#end")
        expect(partner.locator("#partnerState")).to_have_text("Open the conversation first")
        expect(partner.locator("#history")).to_be_empty()

    def test_keyboard_reconnect(self):
        p = self.page
        p.keyboard.press("Tab")
        expect(p.locator("#partner")).to_be_focused()
        p.keyboard.press("Tab")
        p.keyboard.press("Enter")
        self.assertTrue(p.evaluate("document.documentElement.classList.contains('dark')"))
        p.keyboard.press("Tab")
        expect(p.locator("#startLive")).to_be_focused()
        p.keyboard.press("Enter")
        for target in [".policies a:first-child", ".policies a:last-child", "#decline", "#agree", "#yes"]:
            p.keyboard.press("Tab")
            expect(p.locator(target)).to_be_focused()
            if target in ["#agree", "#yes"]:
                p.keyboard.press("Enter")
        expect(p.locator("#state")).to_have_text("Ready. Sign when you like.")
        p.keyboard.press("Tab")
        expect(p.locator("#check")).to_be_focused()
        p.keyboard.press("Space")
        expect(p.locator("#check")).to_be_checked()
        p.keyboard.press("Tab")
        p.keyboard.press("Tab")
        expect(p.locator("#manual")).to_be_focused()
        p.keyboard.press("Enter")
        expect(p.locator("#sign")).to_be_visible()
        self.assertFalse(p.evaluate("bothways.live.opts.handsFree"))
        p.keyboard.press("Shift+Tab")
        p.keyboard.press("Shift+Tab")
        p.keyboard.press("Shift+Tab")
        expect(p.locator("#sign")).to_be_focused()
        p.keyboard.press("Space")
        expect(p.locator("#sign")).to_have_text("I'm done")
        self.assertEqual(p.evaluate("bothways.live.startCount"), 1)
        p.keyboard.press("Shift+Tab")
        p.keyboard.press("Space")
        self.assertTrue(p.evaluate("bothways.live.done"))
        p.click("#mute")
        self.assertFalse(p.evaluate("bothways.live.listening"))
        p.click("#manual")
        self.assertTrue(p.evaluate("bothways.live.opts.handsFree"))
        self.assertFalse(p.evaluate("bothways.live.listening"))
        p.click("#options")
        expect(p.locator("#partner")).to_be_visible()
        p.keyboard.press("Escape")
        p.click("#phrases button:nth-child(2)")
        self.assertEqual(p.evaluate("bothways.live.calls[0].text"), "Please slow down.")

    def test_sample(self):
        p = self.page
        self.key = False
        p.clock.install()
        self.go()
        expect(p.locator("#startNotice")).to_contain_text("key")
        expect(p.locator("#sample.primary")).to_be_visible()
        p.set_viewport_size(dict(width=320,height=640))
        p.click("#sample")
        self.fit()
        p.clock.run_for(2000)
        self.shot("sample-phone")
        p.click("#pause")
        saved = p.locator("#current").text_content()
        p.clock.run_for(3000)
        expect(p.locator("#current")).to_have_text(saved)
        p.click("#pause")
        p.set_viewport_size(dict(width=1366,height=768))
        p.clock.run_for(24000)
        expect(p.locator("#history del")).to_have_text("Thursday afternoon.")
        self.shot("sample-correction")
        p.clock.run_for(24000)
        expect(p.locator("#history .last")).to_have_text("Tuesday afternoon, please.")
        expect(p.locator("#pause")).to_have_text("Replay")
        self.assertTrue(p.evaluate("!bothways.live.opts && !bothways.live.calls.length"))
        p.click("#end")
        expect(p.locator("#sample.primary")).to_be_visible()
        expect(p.locator("#startNotice")).to_contain_text("key")

    def test_interrupted_call(self):
        # Exercise the real connection code, keeping every request inside this page.
        self.fake = False
        self.go()
        result = self.page.evaluate("""async () => {
          const live=bothways.live, stream=new MediaStream(), problems=[];
          live.addEventListener("problem",e=>problems.push(e.detail));
          let calls=0, channel, status=402, cancel=true;
          window.fetch=async (url,options)=>{
            if (url==="/api/session") return Response.json({ice_servers:[]});
            if (options.method==="DELETE") return new Response();
            calls++;
            return new Response("",{status,headers:{Location:"/mock"}});
          };
          window.RTCPeerConnection=class {
            iceGatheringState="complete";
            createDataChannel(){return channel={}}
            addTrack(){return {}} addTransceiver(){}
            createOffer(){} setLocalDescription(){} close(){}
            addEventListener(){if(cancel) live.stop()}
            localDescription={sdp:""};setRemoteDescription(){}
          };
          await live.start({stream});
          const afterEnd=calls;
          cancel=false;
          await live.start({stream});
          status=201;
          await live.start({stream});
          channel.onmessage({data:JSON.stringify({type:"session.admitted"})});
          channel.onclose();
          return [afterEnd,calls,problems,live.state];
        }""")
        self.assertEqual(result, [0,2,["The Sign-Speak account is out of credit.",
                                      "The connection was lost. Start again."],"ended"])

    def test_idle_and_problem(self):
        p = self.page
        p.clock.install()
        self.start()
        self.emit("heard",dict(id=22,text="Keep this.",final=True))
        p.clock.fast_forward(180001)
        expect(p.locator("#problem")).to_have_text("Paused to save credit")
        self.assertTrue(p.evaluate("bothways.live.opts.stream.getTracks().every(t=>t.readyState==='ended')"))
        p.click("#retry")
        expect(p.locator("#state")).to_have_text("Ready. Sign when you like.")
        self.emit("problem","Connection lost")
        expect(p.locator("#current")).to_have_text("Keep this.")
        expect(p.locator("#retry")).to_have_text("Start again")
        p.evaluate("""() => {
            const get = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async () => {
                navigator.mediaDevices.getUserMedia = get;
                throw new DOMException('Unavailable','NotFoundError');
            };
        }""")
        p.click("#retry")
        expect(p.locator("#problem")).to_contain_text("No camera")
        expect(p.locator("#current")).to_have_text("Keep this.")
        p.click("#retry")
        expect(p.locator("#state")).to_have_text("Ready. Sign when you like.")
        p.evaluate("window.dispatchEvent(new Event('pagehide'))")
        self.assertTrue(p.evaluate("bothways.live.stopped"))

    def test_permission(self):
        p = self.page
        p.evaluate("""() => { navigator.mediaDevices.getUserMedia = async () => {
          throw new DOMException('Denied','NotAllowedError');
        }; }""")
        self.begin()
        expect(p.locator("#startNotice")).to_contain_text("Allow the camera")

    def test_missing_clip(self):
        p = self.page
        p.click("#videoChoice")
        expect(p.locator("#useSample")).to_be_hidden()
        expect(p.locator("#useVideo")).to_be_disabled()
        expect(p.locator("#file")).to_be_visible()
        p.click("#cancel")
        p.click("#sample")
        expect(p.locator("#demo")).to_be_visible()
        self.no_requests()

    def test_video(self):
        p = self.page
        # A short local recording supplies both video paths, with no files on disk.
        data = p.evaluate("""async () => {
          if (!window.MediaRecorder || !HTMLCanvasElement.prototype.captureStream ||
              !MediaRecorder.isTypeSupported("video/webm")) return null;
          const c = document.createElement('canvas'), ctx = c.getContext('2d');
          const stream = c.captureStream(12), chunks = [];
          const recorder = new MediaRecorder(stream, {mimeType:'video/webm'});
          recorder.ondataavailable = e => chunks.push(e.data);
          const done = new Promise(resolve => recorder.onstop = resolve);
          recorder.start();
          for (let i=0; i<18; i++) {
            ctx.fillStyle = '#dfeeff'; ctx.fillRect(0,0,300,150);
            ctx.fillStyle = '#1249c9'; ctx.fillRect(10+i*12,55,40,40);
            await new Promise(resolve => setTimeout(resolve,90));
          }
          recorder.stop();
          await done;
          stream.getTracks().forEach(t=>t.stop());
          return btoa(String.fromCharCode(...new Uint8Array(await new Blob(chunks).arrayBuffer())));
        }""")
        if not data:
            self.skipTest("Browser cannot record a canvas as WebM")
        for local in [False, True]:
            self.clip = None if local else base64.b64decode(data)
            self.go()
            p.evaluate("""() => { navigator.mediaDevices.getUserMedia = async () => {
              window.mediaRequests++; throw new DOMException('Denied','NotAllowedError');
            }; }""")
            p.click("#videoChoice")
            if local:
                p.set_input_files("#file", {"name":"video.webm","mimeType":"video/webm","buffer":base64.b64decode(data)})
            else:
                p.click("#useSample")
            expect(p.locator("#videoDialog")).to_contain_text("must have agreed")
            if local:
                self.shot("consent-video")
            p.click("#useVideo")
            expect(p.locator("#yes")).to_be_visible()
            if not local:
                self.shot("consent-generated")
            self.no_requests()
            p.click("#yes")
            label = "Video instead of camera" if local else "AI-generated signer"
            expect(p.locator("#sourceLabel")).to_have_text(label)
            expect(p.locator("#noMic")).to_be_visible()
            expect(p.locator("#sourceLabel")).to_be_visible()
            self.assertTrue(p.evaluate("bothways.live.opts.stream.getAudioTracks().length === 0"))
            expect(p.locator("#preview")).to_have_js_property("videoWidth", 640)
            self.assertEqual(p.evaluate("document.querySelector('#preview').videoHeight"),480)
            p.wait_for_timeout(2250)
            if not local:
                self.shot("video")
            expect(p.locator("#again")).to_be_enabled(timeout=15000)
            expect(p.locator("#sourceLabel")).to_have_text(label)
            pixel = p.evaluate("""() => Array.from(bothways.live.opts.stream.getVideoTracks()[0]
                .canvas.getContext('2d').getImageData(320,240,1,1).data)""")
            self.assertEqual(pixel, [136, 136, 136, 255])
            p.click("#again")
            expect(p.locator("#again")).to_be_disabled()
            expect(p.locator("#sourceLabel")).to_have_text(label)
            p.click("#end")
            if not local:
                p.click("#videoChoice")
                p.click("#useSample")
                p.click("#useVideo")
                p.click("#byText")
                expect(p.locator("#reply")).to_be_visible()
                expect(p.locator("#sourceLabel")).to_be_visible()
                expect(p.locator("#preview")).to_have_js_property("videoWidth", 640)
                self.assertEqual(p.evaluate("mediaRequests"), 1)  # Only the previous Yes.
                self.shot("typing-video")
                p.click("#end")

if __name__ == "__main__":
    unittest.main(verbosity=2)
