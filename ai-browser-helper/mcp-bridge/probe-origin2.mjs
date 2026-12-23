import { WebSocketServer } from "ws";
const wss = new WebSocketServer({ host: "127.0.0.1", port: 17601 });
wss.on("connection", (ws, req) => {
  console.log("connected! origin=", JSON.stringify(req.headers.origin));
  console.log("all headers:", JSON.stringify(req.headers).slice(0, 400));
});
console.log("listening 17601, log any connection (60s)...");
setTimeout(() => process.exit(0), 60000);
