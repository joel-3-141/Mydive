import "./App.css";
import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

const WS_BASE = "ws://127.0.0.1:8765/ws";

function PillView() {
  const [input, setInput] = useState("");
  const [status, setStatus] = useState("Connecting...");
  const [connected, setConnected] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let ws: WebSocket | undefined;
    let timer: number | undefined;

    const connect = () => {
      ws = new WebSocket(`${WS_BASE}/pill`);
      wsRef.current = ws;

      ws.onopen = () => {
        setConnected(true);
        setStatus("Ready");
      };
      ws.onmessage = (e) => {
        const data = JSON.parse(e.data);
        if (data.status) setStatus(data.status);
      };
      ws.onclose = () => {
        setConnected(false);
        setStatus("Reconnecting...");
        timer = window.setTimeout(connect, 1500);
      };
    };

    connect();
    return () => {
      if (timer !== undefined) window.clearTimeout(timer);
      ws?.close();
    };
  }, []);

  const sendCommand = () => {
    const trimmed = input.trim();
    if (!trimmed || wsRef.current?.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify({ event: "command", text: trimmed }));
    setInput("");
  };

  const triggerStop = () => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ event: "stop" }));
    }
  };

  return (
    <div
      data-tauri-drag-region
      style={{
        display: "flex",
        alignItems: "center",
        gap: "8px",
        height: "52px",
        margin: "6px",
        padding: "0 14px",
        borderRadius: "999px",
        background: "rgba(18, 18, 22, 0.9)",
        border: "1px solid rgba(255, 255, 255, 0.15)",
        color: "#fff",
        boxShadow: "0 8px 24px rgba(0,0,0,0.35)",
        cursor: "grab",
      }}
    >
      <span
        data-tauri-drag-region
        title={status}
        style={{
          fontWeight: 600,
          fontSize: "13px",
          whiteSpace: "nowrap",
          color: connected ? "#4ade80" : "#facc15",
        }}
      >
        ● MyDive
      </span>
      <input
        type="text"
        value={input}
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && sendCommand()}
        placeholder={connected ? "Type a command + Enter..." : "Waiting for backend..."}
        style={{
          flex: 1,
          minWidth: 0,
          background: "rgba(255,255,255,0.08)",
          border: "none",
          borderRadius: "8px",
          padding: "6px 10px",
          color: "#fff",
          outline: "none",
          fontSize: "13px",
        }}
      />
      <button
        onClick={triggerStop}
        style={{
          background: "#f59e0b",
          color: "#111",
          border: "none",
          borderRadius: "999px",
          padding: "5px 10px",
          fontWeight: 700,
          fontSize: "12px",
          cursor: "pointer",
        }}
      >
        Stop
      </button>
      <button
        onClick={() => invoke("quit_app")}
        title="Quit MyDive"
        style={{
          background: "#ef4444",
          color: "#fff",
          border: "none",
          borderRadius: "999px",
          width: "26px",
          height: "26px",
          fontWeight: 700,
          cursor: "pointer",
        }}
      >
        ×
      </button>
    </div>
  );
}

type Shape =
  | { type: "circle"; x: number; y: number; r: number; color?: string }
  | { type: "box"; x: number; y: number; w: number; h: number; color?: string }
  | { type: "label"; x: number; y: number; text: string };

function OverlayView() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    };
    resize();
    window.addEventListener("resize", resize);

    const drawShapes = async (shapes: Shape[]) => {
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      if (shapes.length === 0) return;

      let ox = 0;
      let oy = 0;
      try {
        [ox, oy] = await invoke<[number, number]>("get_overlay_origin");
      } catch {
        // fallback to (0, 0)
      }

      for (const s of shapes) {
        if (s.type === "box") {
          ctx.strokeStyle = s.color || "#22c55e";
          ctx.lineWidth = 3;
          ctx.strokeRect(s.x - ox, s.y - oy, s.w, s.h);
        } else if (s.type === "circle") {
          ctx.beginPath();
          ctx.arc(s.x - ox, s.y - oy, s.r, 0, Math.PI * 2);
          ctx.strokeStyle = s.color || "#3b82f6";
          ctx.lineWidth = 4;
          ctx.stroke();
        } else if (s.type === "label") {
          ctx.font = "14px system-ui";
          const pad = 10;
          const tw = ctx.measureText(s.text).width;
          const lx = Math.max(4, s.x - ox);
          const ly = Math.max(4, s.y - oy);
          ctx.fillStyle = "rgba(18, 18, 22, 0.88)";
          ctx.fillRect(lx, ly, tw + pad * 2, 30);
          ctx.fillStyle = "#ffffff";
          ctx.fillText(s.text, lx + pad, ly + 20);
        }
      }
    };

    let ws: WebSocket | undefined;
    let timer: number | undefined;

    const connect = () => {
      ws = new WebSocket(`${WS_BASE}/overlay`);
      ws.onmessage = (e) => {
        const data = JSON.parse(e.data);
        if (data.action === "clear") {
          drawShapes([]);
        } else if (data.action === "draw" && Array.isArray(data.shapes)) {
          drawShapes(data.shapes);
        }
      };
      ws.onclose = () => {
        timer = window.setTimeout(connect, 1500);
      };
    };

    connect();
    return () => {
      window.removeEventListener("resize", resize);
      if (timer !== undefined) window.clearTimeout(timer);
      ws?.close();
    };
  }, []);

  return <canvas ref={canvasRef} style={{ width: "100vw", height: "100vh", display: "block" }} />;
}

export default function App() {
  const view = new URLSearchParams(window.location.search).get("view");
  return view === "overlay" ? <OverlayView /> : <PillView />;
}