from pathlib import Path

import webview


class API:
    def ping(self):
        Path("C:/Users/38149/Desktop/DSH/voice2json/ping.txt").write_text("ping-ok", encoding="utf-8")
        return {"ok": True, "msg": "pong"}


HTML = """
<body style="font:20px 'Microsoft YaHei UI';padding:40px">
waiting...
<script>
setTimeout(async () => {
  try {
    const r = await pywebview.api.ping();
    document.body.innerText = "GOT " + JSON.stringify(r);
  } catch (e) {
    document.body.innerText = "ERR " + e;
  }
}, 800);
</script>
</body>
"""

webview.create_window("jsapi-test", html=HTML, js_api=API(), width=560, height=320)
webview.start(gui="edgechromium")
