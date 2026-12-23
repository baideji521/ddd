
import subprocess, secrets, json, os, base64, zipfile, glob, socket, ssl, hashlib, struct, time, urllib.request
base=r"D:\签到中心\abh-remote-20261221"
for d in ["agent","controller","relay"]: os.makedirs(os.path.join(base,d),exist_ok=True)
FILES={
 "agent/agent.js":"Ly8g5a+55pa556uv5bCP5qGl77ya5pys5py6MTc2MDHmjqXmianlsZXvvIzkuLvliqjov55IYeacjeWKoeWZqOS4rei9rOOAguWPqui9rOWPkeaJqeWxleWRveS7pO+8jOaXoHNoZWxsL+aWh+S7tuWKn+iDveOAggppbXBvcnQgeyBXZWJTb2NrZXRTZXJ2ZXIsIFdlYlNvY2tldCB9IGZyb20gIndzIjsKaW1wb3J0IGZzIGZyb20gIm5vZGU6ZnMiOwpjb25zdCBjZmc9SlNPTi5wYXJzZShmcy5yZWFkRmlsZVN5bmMobmV3IFVSTCgiLi9jb25maWcuanNvbiIsaW1wb3J0Lm1ldGEudXJsKSwidXRmOCIpKTsKaWYoIWNmZy5yZWxheVVybHx8IWNmZy5wYWlyQ29kZSl7Y29uc29sZS5lcnJvcigiY29uZmlnLmpzb27nvLpyZWxheVVybC9wYWlyQ29kZSIpO3Byb2Nlc3MuZXhpdCgxKX0KbGV0IGV4dD1udWxsLCByZWxheT1udWxsLCByZXRyeT0xMDAwOwpjb25zdCB3c3M9bmV3IFdlYlNvY2tldFNlcnZlcih7aG9zdDoiMTI3LjAuMC4xIixwb3J0OjE3NjAxfSk7CmNvbnNvbGUubG9nKCLmnKzmnLrlsI/moaUgMTI3LjAuMC4xOjE3NjAx77yM562JQ2hyb21l5omp5bGV6L+e5o6l4oCmIik7Cndzcy5vbigiY29ubmVjdGlvbiIsKHdzLHJlcSk9PnsKICBjb25zdCBvcmlnaW49cmVxLmhlYWRlcnM/Lm9yaWdpbnx8IiI7CiAgaWYoIS9eY2hyb21lLWV4dGVuc2lvbjpcL1wvW2EtcF17MzJ9JC8udGVzdChvcmlnaW4pKXt3cy5jbG9zZSgxMDA4LCJvbmx5IGV4dGVuc2lvbiIpO3JldHVybn0KICBleHQ9d3M7IGNvbnNvbGUubG9nKCLmianlsZXlt7Lov57mjqUiKTsKICB3cy5vbigibWVzc2FnZSIscmF3PT57IGxldCBtO3RyeXttPUpTT04ucGFyc2UocmF3KX1jYXRjaHtyZXR1cm59CiAgICBpZihtLnR5cGU9PT0iaGVsbG8iKXsgd3Muc2VuZChKU09OLnN0cmluZ2lmeSh7dHlwZToiaGVsbG8tYWNrIixicm93c2VySWQ6bS5icm93c2VySWR8fCJyZW1vdGUtMTc2MDEiLGJyb3dzZXJzOlt7YnJvd3NlcklkOm0uYnJvd3NlcklkfHwicmVtb3RlLTE3NjAxIixuYW1lOm0uYnJvd3Nlck5hbWV8fGNmZy5uYW1lfHwi6L+c56iLQ2hyb21lIixwb3J0OjE3NjAxLGNvbm5lY3RlZDp0cnVlfV19KSk7IH0KICAgIGlmKHJlbGF5Py5yZWFkeVN0YXRlPT09MSkgcmVsYXkuc2VuZChKU09OLnN0cmluZ2lmeShtKSk7CiAgfSk7CiAgd3Mub24oImNsb3NlIiwoKT0+e2lmKGV4dD09PXdzKWV4dD1udWxsO2NvbnNvbGUubG9nKCLmianlsZXmlq3lvIAiKX0pOwogIGNvbnN0IGhiPXNldEludGVydmFsKCgpPT57aWYod3MucmVhZHlTdGF0ZT09PTEpd3Muc2VuZChKU09OLnN0cmluZ2lmeSh7dHlwZToicGluZyJ9KSl9LDIwMDAwKTsKICB3cy5vbigiY2xvc2UiLCgpPT5jbGVhckludGVydmFsKGhiKSk7Cn0pOwpmdW5jdGlvbiBjb25uZWN0UmVsYXkoKXsKICByZWxheT1uZXcgV2ViU29ja2V0KGNmZy5yZWxheVVybCk7CiAgcmVsYXkub24oIm9wZW4iLCgpPT57cmV0cnk9MTAwMDtyZWxheS5zZW5kKEpTT04uc3RyaW5naWZ5KHt0eXBlOiJhdXRoIixyb2xlOiJhZ2VudCIsY29kZTpjZmcucGFpckNvZGUsbmFtZTpjZmcubmFtZXx8Iui/nOeoi0Nocm9tZSJ9KSk7Y29uc29sZS5sb2coIuW3sui/nuS4rei9rCIsY2ZnLnJlbGF5VXJsKX0pOwogIHJlbGF5Lm9uKCJtZXNzYWdlIixyYXc9PntsZXQgbTt0cnl7bT1KU09OLnBhcnNlKHJhdyl9Y2F0Y2h7cmV0dXJufQogICAgaWYobS50eXBlPT09ImNvbW1hbmQiKXsKICAgICAgaWYoIWV4dHx8ZXh0LnJlYWR5U3RhdGUhPT0xKXtyZWxheS5zZW5kKEpTT04uc3RyaW5naWZ5KHt0eXBlOiJyZXN1bHQiLGlkOm0uaWQsb2s6ZmFsc2UsZXJyb3I6IuWvueaWuUNocm9tZeaJqeWxleacqui/nuaOpSJ9KSk7cmV0dXJufQogICAgICBleHQuc2VuZChKU09OLnN0cmluZ2lmeShtKSk7CiAgICB9fSk7CiAgcmVsYXkub24oImNsb3NlIiwoKT0+e2NvbnNvbGUubG9nKGDkuK3ovazmlq3lvIDvvIwke3JldHJ5LzEwMDB956eS5ZCO6YeN6L+eYCk7c2V0VGltZW91dChjb25uZWN0UmVsYXkscmV0cnkpO3JldHJ5PU1hdGgubWluKHJldHJ5KjIsMzAwMDApfSk7CiAgcmVsYXkub24oImVycm9yIixlPT5jb25zb2xlLmxvZygi5Lit6L2s6ZSZ6K+vIixlLm1lc3NhZ2UpKTsKfQpjb25uZWN0UmVsYXkoKTsK",
 "controller/controller.js":"Ly8gSGHnq6/mjqfliLblmajvvJrmnKzmnLpIVFRQIDEyNy4wLjAuMToxODc2Nu+8jFBPU1QgL2NtZCB7YWN0aW9uLHBhcmFtc33vvIxHRVQgL3N0YXR1cwovLyBjb25maWcuanNvbjoge3JlbGF5VXJsLCBhZG1pblRva2VufQppbXBvcnQgeyBXZWJTb2NrZXQgfSBmcm9tICJ3cyI7CmltcG9ydCBodHRwIGZyb20gIm5vZGU6aHR0cCI7IGltcG9ydCBmcyBmcm9tICJub2RlOmZzIjsKY29uc3QgY2ZnPUpTT04ucGFyc2UoZnMucmVhZEZpbGVTeW5jKG5ldyBVUkwoIi4vY29uZmlnLmpzb24iLGltcG9ydC5tZXRhLnVybCksInV0ZjgiKSk7CmxldCByZWxheT1udWxsLHNlcT0wLHBlbmRpbmc9bmV3IE1hcCgpLGFnZW50T25saW5lPWZhbHNlOwpmdW5jdGlvbiBjb25uZWN0KCl7CiAgcmVsYXk9bmV3IFdlYlNvY2tldChjZmcucmVsYXlVcmwpOwogIHJlbGF5Lm9uKCJvcGVuIiwoKT0+cmVsYXkuc2VuZChKU09OLnN0cmluZ2lmeSh7dHlwZToiYXV0aCIscm9sZToiY29udHJvbGxlciIsdG9rZW46Y2ZnLmFkbWluVG9rZW59KSkpOwogIHJlbGF5Lm9uKCJtZXNzYWdlIixyYXc9PntsZXQgbTt0cnl7bT1KU09OLnBhcnNlKHJhdyl9Y2F0Y2h7cmV0dXJufQogICAgaWYobS50eXBlPT09ImF1dGgtb2siKXthZ2VudE9ubGluZT0hIW0uYWdlbnRPbmxpbmU7Y29uc29sZS5sb2coIuS4rei9rOW3sui/nu+8jOWvueaWueWcqOe6vzoiLGFnZW50T25saW5lKX0KICAgIGlmKG0udHlwZT09PSJhZ2VudC1zdGF0dXMiKXthZ2VudE9ubGluZT0hIW0ub25saW5lO2NvbnNvbGUubG9nKCLlr7nmlrnlnKjnur86IixhZ2VudE9ubGluZSl9CiAgICBpZihtLnR5cGU9PT0icmVzdWx0IiYmcGVuZGluZy5oYXMobS5pZCkpe3BlbmRpbmcuZ2V0KG0uaWQpKG0pO3BlbmRpbmcuZGVsZXRlKG0uaWQpfQogIH0pOwogIHJlbGF5Lm9uKCJjbG9zZSIsKCk9PnthZ2VudE9ubGluZT1mYWxzZTtzZXRUaW1lb3V0KGNvbm5lY3QsMzAwMCl9KTsKICByZWxheS5vbigiZXJyb3IiLGU9PmNvbnNvbGUubG9nKGUubWVzc2FnZSkpOwp9CmNvbm5lY3QoKTsKaHR0cC5jcmVhdGVTZXJ2ZXIoKHJlcSxyZXMpPT57CiAgY29uc3Qgc2VuZD0oYyxvKT0+e3Jlcy53cml0ZUhlYWQoYyx7ImNvbnRlbnQtdHlwZSI6ImFwcGxpY2F0aW9uL2pzb24ifSk7cmVzLmVuZChKU09OLnN0cmluZ2lmeShvKSl9OwogIGlmKHJlcS51cmw9PT0iL3N0YXR1cyIpIHJldHVybiBzZW5kKDIwMCx7b2s6dHJ1ZSxhZ2VudE9ubGluZX0pOwogIGlmKHJlcS51cmw9PT0iL2NtZCImJnJlcS5tZXRob2Q9PT0iUE9TVCIpewogICAgbGV0IGJvZHk9IiI7cmVxLm9uKCJkYXRhIixkPT5ib2R5Kz1kKTtyZXEub24oImVuZCIsKCk9PnsKICAgICAgbGV0IGo7dHJ5e2o9SlNPTi5wYXJzZShib2R5KX1jYXRjaHtyZXR1cm4gc2VuZCg0MDAse29rOmZhbHNlLGVycm9yOiJiYWQganNvbiJ9KX0KICAgICAgaWYoIWouYWN0aW9uKSByZXR1cm4gc2VuZCg0MDAse29rOmZhbHNlLGVycm9yOiLnvLphY3Rpb24ifSk7CiAgICAgIGNvbnN0IGlkPSJyIisoKytzZXEpOwogICAgICBjb25zdCB0aW1lcj1zZXRUaW1lb3V0KCgpPT57cGVuZGluZy5kZWxldGUoaWQpO3NlbmQoNTA0LHtvazpmYWxzZSxlcnJvcjoi6LaF5pe2In0pfSxOdW1iZXIoai50aW1lb3V0TXN8fDYwMDAwKSk7CiAgICAgIHBlbmRpbmcuc2V0KGlkLG09PntjbGVhclRpbWVvdXQodGltZXIpO3NlbmQoMjAwLG0pfSk7CiAgICAgIHJlbGF5LnNlbmQoSlNPTi5zdHJpbmdpZnkoe3R5cGU6ImNvbW1hbmQiLGlkLGFjdGlvbjpqLmFjdGlvbixwYXJhbXM6ai5wYXJhbXN8fHt9fSkpOwogICAgfSk7cmV0dXJuOwogIH0KICBzZW5kKDQwNCx7b2s6ZmFsc2V9KTsKfSkubGlzdGVuKDE4NzY2LCIxMjcuMC4wLjEiLCgpPT5jb25zb2xlLmxvZygiSGHnq6/mjqfliLblj6MgaHR0cDovLzEyNy4wLjAuMToxODc2NiAgUE9TVCAvY21kICBHRVQgL3N0YXR1cyIpKTsK",
 "relay/relay.js":"Ly8gQUnlpb3luK7miYvov5znqIvkuK3ovazvvJrlj6rovazlj5HmianlsZXlkb3ku6TvvIzkuI3miafooYzku7vkvZXmnKzmnLrlkb3ku6TjgIIKLy8g546v5aKD5Y+Y6YePOiBSRUxBWV9QT1JUKOm7mOiupDE4NzY1KSBQQUlSX0NPREUo5a+55pa56YWN5a+556CBLOW/heWhqykgQURNSU5fVE9LRU4oSGHnq6/ku6TniYws5b+F5aGrKQppbXBvcnQgeyBXZWJTb2NrZXRTZXJ2ZXIgfSBmcm9tICJ3cyI7CmltcG9ydCBjcnlwdG8gZnJvbSAibm9kZTpjcnlwdG8iOwpjb25zdCBwb3J0ID0gTnVtYmVyKHByb2Nlc3MuZW52LlJFTEFZX1BPUlQgfHwgMTg3NjUpOwpjb25zdCBwYWlyQ29kZSA9IHByb2Nlc3MuZW52LlBBSVJfQ09ERSB8fCAiIjsKY29uc3QgYWRtaW5Ub2tlbiA9IHByb2Nlc3MuZW52LkFETUlOX1RPS0VOIHx8ICIiOwppZiAocGFpckNvZGUubGVuZ3RoIDwgMTYgfHwgYWRtaW5Ub2tlbi5sZW5ndGggPCAxNikgeyBjb25zb2xlLmVycm9yKCJQQUlSX0NPREXlkoxBRE1JTl9UT0tFTuW/hemhu+WQhOiHs+WwkTE25L2NIik7IHByb2Nlc3MuZXhpdCgxKTsgfQpjb25zdCBlcSA9IChhLGIpPT57IGNvbnN0IHg9QnVmZmVyLmZyb20oU3RyaW5nKGEpKSx5PUJ1ZmZlci5mcm9tKFN0cmluZyhiKSk7IHJldHVybiB4Lmxlbmd0aD09PXkubGVuZ3RoICYmIGNyeXB0by50aW1pbmdTYWZlRXF1YWwoeCx5KTsgfTsKbGV0IGFnZW50PW51bGwsIGNvbnRyb2xsZXJzPW5ldyBTZXQoKSwgYWdlbnRNZXRhPW51bGw7CmNvbnN0IHdzcz1uZXcgV2ViU29ja2V0U2VydmVyKHtob3N0OiIxMjcuMC4wLjEiLHBvcnR9KTsKY29uc29sZS5sb2coYHJlbGF5IGxpc3RlbmluZyAxMjcuMC4wLjE6JHtwb3J0fSAo5YmN6Z2i55SobmdpbngvQ2FkZHnlgZp3c3Plj43ku6MpYCk7Cndzcy5vbigiY29ubmVjdGlvbiIsKHdzLHJlcSk9PnsKICBsZXQgcm9sZT1udWxsOwogIGNvbnN0IGF1dGhUaW1lcj1zZXRUaW1lb3V0KCgpPT53cy5jbG9zZSgxMDA4LCJhdXRoIHRpbWVvdXQiKSw1MDAwKTsKICB3cy5vbigibWVzc2FnZSIscmF3PT57CiAgICBsZXQgbTsgdHJ5e209SlNPTi5wYXJzZShyYXcpfWNhdGNoe3JldHVybn0KICAgIGlmKCFyb2xlKXsKICAgICAgaWYobS50eXBlIT09ImF1dGgiKXt3cy5jbG9zZSgxMDA4LCJhdXRoIGZpcnN0Iik7cmV0dXJufQogICAgICBpZihtLnJvbGU9PT0iYWdlbnQiICYmIGVxKG0uY29kZSxwYWlyQ29kZSkpeyByb2xlPSJhZ2VudCI7IGFnZW50PXdzOyBhZ2VudE1ldGE9e25hbWU6U3RyaW5nKG0ubmFtZXx8InJlbW90ZSIpLHNpbmNlOm5ldyBEYXRlKCkudG9JU09TdHJpbmcoKX07IGNsZWFyVGltZW91dChhdXRoVGltZXIpOyB3cy5zZW5kKEpTT04uc3RyaW5naWZ5KHt0eXBlOiJhdXRoLW9rIixyb2xlfSkpOyBjb25zb2xlLmxvZygiYWdlbnQgb25saW5lIixhZ2VudE1ldGEubmFtZSk7IGJyb2FkY2FzdCh7dHlwZToiYWdlbnQtc3RhdHVzIixvbmxpbmU6dHJ1ZSxtZXRhOmFnZW50TWV0YX0pOyB9CiAgICAgIGVsc2UgaWYobS5yb2xlPT09ImNvbnRyb2xsZXIiICYmIGVxKG0udG9rZW4sYWRtaW5Ub2tlbikpeyByb2xlPSJjb250cm9sbGVyIjsgY29udHJvbGxlcnMuYWRkKHdzKTsgY2xlYXJUaW1lb3V0KGF1dGhUaW1lcik7IHdzLnNlbmQoSlNPTi5zdHJpbmdpZnkoe3R5cGU6ImF1dGgtb2siLHJvbGUsYWdlbnRPbmxpbmU6ISFhZ2VudCxtZXRhOmFnZW50TWV0YX0pKTsgY29uc29sZS5sb2coImNvbnRyb2xsZXIgb25saW5lIik7IH0KICAgICAgZWxzZSB3cy5jbG9zZSgxMDA4LCJiYWQgY3JlZGVudGlhbCIpOwogICAgICByZXR1cm47CiAgICB9CiAgICBpZihyb2xlPT09ImNvbnRyb2xsZXIiKXsKICAgICAgaWYobS50eXBlPT09InN0YXR1cyIpeyB3cy5zZW5kKEpTT04uc3RyaW5naWZ5KHt0eXBlOiJhZ2VudC1zdGF0dXMiLG9ubGluZTohIWFnZW50LG1ldGE6YWdlbnRNZXRhfSkpOyByZXR1cm47IH0KICAgICAgaWYobS50eXBlPT09ImNvbW1hbmQiKXsKICAgICAgICBpZighYWdlbnR8fGFnZW50LnJlYWR5U3RhdGUhPT0xKXsgd3Muc2VuZChKU09OLnN0cmluZ2lmeSh7dHlwZToicmVzdWx0IixpZDptLmlkLG9rOmZhbHNlLGVycm9yOiLlr7nmlrnkuI3lnKjnur8ifSkpOyByZXR1cm47IH0KICAgICAgICBhZ2VudC5zZW5kKEpTT04uc3RyaW5naWZ5KG0pKTsgcmV0dXJuOwogICAgICB9CiAgICB9CiAgICBpZihyb2xlPT09ImFnZW50IiAmJiBbInJlc3VsdCIsImV2ZW50IiwiaGVsbG8iLCJicm93c2VycyJdLmluY2x1ZGVzKG0udHlwZSkpIGJyb2FkY2FzdChtKTsKICB9KTsKICB3cy5vbigiY2xvc2UiLCgpPT57IGNsZWFyVGltZW91dChhdXRoVGltZXIpOyBpZih3cz09PWFnZW50KXthZ2VudD1udWxsO2FnZW50TWV0YT1udWxsO2Jyb2FkY2FzdCh7dHlwZToiYWdlbnQtc3RhdHVzIixvbmxpbmU6ZmFsc2V9KTtjb25zb2xlLmxvZygiYWdlbnQgb2ZmbGluZSIpO30gY29udHJvbGxlcnMuZGVsZXRlKHdzKTsgfSk7Cn0pOwpmdW5jdGlvbiBicm9hZGNhc3QobSl7IGZvcihjb25zdCBjIG9mIGNvbnRyb2xsZXJzKSBpZihjLnJlYWR5U3RhdGU9PT0xKSBjLnNlbmQoSlNPTi5zdHJpbmdpZnkobSkpOyB9CnNldEludGVydmFsKCgpPT57IGZvcihjb25zdCB3cyBvZiB3c3MuY2xpZW50cykgaWYod3MucmVhZHlTdGF0ZT09PTEpIHdzLnBpbmcoKTsgfSwyMDAwMCk7Cg==",
 "agent/package.json":"eyJuYW1lIjoiYWJoLXJlbW90ZS1hZ2VudCIsInByaXZhdGUiOnRydWUsInR5cGUiOiJtb2R1bGUiLCJkZXBlbmRlbmNpZXMiOnsid3MiOiJeOC4xOC4wIn19",
 "controller/package.json":"eyJuYW1lIjoiYWJoLXJlbW90ZS1jb250cm9sbGVyIiwicHJpdmF0ZSI6dHJ1ZSwidHlwZSI6Im1vZHVsZSIsImRlcGVuZGVuY2llcyI6eyJ3cyI6Il44LjE4LjAifX0=",
 "relay/package.json":"eyJuYW1lIjoiYWJoLXJlbW90ZS1yZWxheSIsInByaXZhdGUiOnRydWUsInR5cGUiOiJtb2R1bGUiLCJkZXBlbmRlbmNpZXMiOnsid3MiOiJeOC4xOC4wIn19",
}
for rel,data in FILES.items():
    open(os.path.join(base,rel),"wb").write(base64.b64decode(data))
cfgp=os.path.join(base,"secrets-local.json")
if os.path.exists(cfgp): s=json.load(open(cfgp))
else:
    s={"pair":secrets.token_hex(32),"admin":secrets.token_hex(32)}
    json.dump(s,open(cfgp,"w"))
url="wss://liweichun.<REDACTED-TUNNEL>:8443/abh-relay"
json.dump({"relayUrl":url,"adminToken":s["admin"]},open(os.path.join(base,"controller","config.json"),"w"))
json.dump({"relayUrl":url,"pairCode":s["pair"],"name":"对方Chrome"},open(os.path.join(base,"agent","config.json"),"w"))
print("configs written, pair/admin len",len(s["pair"]),len(s["admin"]))
relay_b64=FILES["relay/relay.js"]
bash=r"""set -e
ts=$(date +%Y%m%d%H%M%S); mkdir -p /root/abh-backup-$ts; cp -a /etc/nginx /root/abh-backup-$ts/; ufw status verbose > /root/abh-backup-$ts/ufw.txt 2>/dev/null || true; echo backup=/root/abh-backup-$ts
ls -l /usr/local/etc/xray/cert/fullchain.pem /usr/local/etc/xray/cert/privkey.pem
if ! command -v node >/dev/null; then curl -fsSL https://deb.nodesource.com/setup_20.x | bash - >/tmp/nodesource.log 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y nodejs >/tmp/nodeinstall.log 2>&1; fi
node -v; npm -v
mkdir -p /opt/abh-relay
echo '__RELAY_B64__' | base64 -d > /opt/abh-relay/relay.js
printf '%s' '{"name":"abh-remote-relay","private":true,"type":"module","dependencies":{"ws":"^8.18.0"}}' > /opt/abh-relay/package.json
cd /opt/abh-relay && npm install --omit=dev --no-audit --no-fund >/tmp/abh-npm.log 2>&1; tail -2 /tmp/abh-npm.log
umask 077; printf 'RELAY_PORT=18765\nPAIR_CODE=__PAIR__\nADMIN_TOKEN=__ADMIN__\n' > /etc/abh-relay.env; chmod 600 /etc/abh-relay.env
cat > /etc/systemd/system/abh-relay.service <<'UNIT'
[Unit]
Description=AI helper remote relay
After=network.target
[Service]
EnvironmentFile=/etc/abh-relay.env
WorkingDirectory=/opt/abh-relay
ExecStart=/usr/bin/node /opt/abh-relay/relay.js
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload; systemctl enable --now abh-relay; sleep 2; systemctl is-active abh-relay; ss -tlnp | grep 18765
cat > /etc/nginx/sites-available/abh-relay8443.conf <<'NGINX'
server {
    listen 8443 ssl;
    server_name liweichun.<REDACTED-TUNNEL>;
    ssl_certificate /usr/local/etc/xray/cert/fullchain.pem;
    ssl_certificate_key /usr/local/etc/xray/cert/privkey.pem;
    location /abh-relay {
        proxy_pass http://127.0.0.1:18765;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        proxy_buffering off;
    }
    location / { return 404; }
}
NGINX
ln -sf /etc/nginx/sites-available/abh-relay8443.conf /etc/nginx/sites-enabled/abh-relay8443.conf
nginx -t
systemctl reload nginx
ufw allow 8443/tcp comment 'abh-relay wss'
ufw status | grep 8443
python3 - <<'PYEOF2'
import base64,re,os
p='/root/.acme.sh/liweichun.<REDACTED-TUNNEL>_ecc/liweichun.<REDACTED-TUNNEL>.conf'
if os.path.exists(p):
    t=open(p).read()
    cmd="systemctl restart xray 2>/dev/null || true; systemctl reload nginx 2>/dev/null || true"
    enc=base64.b64encode(cmd.encode()).decode()
    t2=re.sub(r"Le_ReloadCmd='[^']*'", "Le_ReloadCmd='__ACME_BASE64__START_"+enc+"__ACME_BASE64__END_'", t)
    open(p,'w').write(t2); print('acme reloadcmd updated', t!=t2)
else:
    print('acme conf not found, skipped')
PYEOF2
sleep 1; ss -tlnp | grep -E ':(443|8443|18765) '; systemctl is-active xray nginx abh-relay; curl -sk -o /dev/null -w '8443 https code %{http_code}\n' https://liweichun.<REDACTED-TUNNEL>:8443/ || true
echo DEPLOY_OK
"""
bash=bash.replace(chr(13),"").replace("__RELAY_B64__",relay_b64).replace("__PAIR__",s["pair"]).replace("__ADMIN__",s["admin"])
keys=[p for p in glob.glob(os.path.expanduser("~/.ssh/*")) if "liweichun" in os.path.basename(p) and not p.endswith(".pub")]
assert keys, "no ssh key"
r=subprocess.run(["ssh","-i",keys[0],"-o","BatchMode=yes","-o","StrictHostKeyChecking=accept-new","-o","ConnectTimeout=20","root@169.239.128.14","bash -s"],input=bash.encode(),capture_output=True,timeout=280, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print(r.stdout.decode(errors="ignore")[-5000:]); print("STDERR",r.stderr.decode(errors="ignore")[-2000:]); print("rc",r.returncode)
assert r.returncode==0 and b"DEPLOY_OK" in r.stdout, "deploy failed"
# package other-party zip: extension copy + agent prefilled PAIR only
ext_src=r"D:\ai-browser-helper"
zpath=os.path.join(base,"AI好帮手远程版_对方安装包_预填.zip")
count=0
with zipfile.ZipFile(zpath,"w",zipfile.ZIP_DEFLATED) as z:
    for root,dirs,files in os.walk(ext_src):
        dirs[:]=[d for d in dirs if d not in ("tests","docs","skills","mcp-bridge","node_modules")]
        for f in files:
            if f.endswith((".zip",".bak")) or ".bak-" in f or f in ("HANDOFF.md","README.md"): continue
            full=os.path.join(root,f); rel=os.path.relpath(full,ext_src)
            z.write(full,"extension/"+rel); count+=1
    for rel in ["agent/agent.js","agent/package.json","agent/config.json"]:
        z.write(os.path.join(base,rel),rel)
    bat="@echo off\r\nchcp 65001 >nul\r\ncd /d %~dp0agent\r\nwhere node >nul 2>nul || (echo Install Node.js LTS first https://nodejs.org & pause & exit)\r\nif not exist node_modules npm install --omit=dev\r\nnode agent.js\r\npause\r\n"
    z.writestr("一键启动小桥.bat",bat)
    readme="1. 装Node.js LTS (nodejs.org)\n2. Chrome打开 chrome://extensions 开开发者模式, 加载已解压扩展, 选 extension 文件夹\n3. 双击 一键启动小桥.bat, 不要关窗口\n4. 登录Facebook保持Chrome开着\n"
    z.writestr("说明.txt",readme)
print("zip",zpath,os.path.getsize(zpath),"extension files",count)
# verify no admin in zip, pair present
with zipfile.ZipFile(zpath) as z:
    blob=b"".join(z.read(n) for n in z.namelist())
    print("zip has admin?", s["admin"].encode() in blob, "has pair?", s["pair"].encode() in blob, "has manifest?", "extension/manifest.json" in z.namelist())
# acceptance: controller status + agent auth via raw websocket
proc=subprocess.Popen(["node","controller.js"],cwd=os.path.join(base,"controller"),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
try:
    time.sleep(4)
    print("controller /status", urllib.request.urlopen("http://127.0.0.1:18766/status",timeout=5).read().decode())
finally:
    proc.terminate()
def ws_auth(role,cred_key,cred):
    ctx=ssl.create_default_context()
    sock=ctx.wrap_socket(socket.create_connection(("liweichun.<REDACTED-TUNNEL>",8443),timeout=10),server_hostname="liweichun.<REDACTED-TUNNEL>")
    key=base64.b64encode(os.urandom(16)).decode()
    req=("GET /abh-relay HTTP/1.1\r\nHost: liweichun.<REDACTED-TUNNEL>:8443\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: "+key+"\r\nSec-WebSocket-Version: 13\r\n\r\n")
    sock.sendall(req.encode()); resp=sock.recv(4096).decode(errors="ignore")
    print(role,"handshake",resp.splitlines()[0] if resp else "empty")
    payload=json.dumps({"type":"auth","role":role,cred_key:cred,"name":"验收测试"}).encode()
    mask=os.urandom(4); masked=bytes(b^mask[i%4] for i,b in enumerate(payload))
    hdr=bytes([0x81,0x80|len(payload)])+mask if len(payload)<126 else bytes([0x81,0x80|126])+struct.pack(">H",len(payload))+mask
    sock.sendall(hdr+masked); data=sock.recv(4096)
    print(role,"reply",data[2:].decode(errors="ignore")[:200])
    sock.close()
ws_auth("agent","code",s["pair"])
ws_auth("controller","token",s["admin"])
for p in [17601,17602]:
    sk=socket.socket(); sk.settimeout(1); print("LAN",p,sk.connect_ex(("127.0.0.1",p))==0); sk.close()
print("ALL_OK")
