import "./App.css";
import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

const WS_BASE = "ws://127.0.0.1:8765/ws";

function PillView() {
  const [input, setInput] = useState("");
  const [status, setStatus] = useState("Connecting...");
  const [connected, setConnected] = useState(false);
  const [pending, setPending] = useState(false);
  const [mode, setMode] = useState<"guide" | "act">("guide");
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
        if (data.status !== undefined) setStatus(data.status);
        if (typeof data.pending === "boolean") setPending(data.pending);
        if (data.mode === "guide" || data.mode === "act") setMode(data.mode);
      };
      ws.onclose = () => {
        setConnected(false);
        setPending(false);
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

  const triggerConfirm = () => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ event: "confirm" }));
    }
  };

  const sendCommand = () => {
    const trimmed = input.trim();
    if (!trimmed) {
      if (pending) triggerConfirm();
      return;
    }
    if (wsRef.current?.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify({ event: "command", text: trimmed }));
    setInput("");
  };

  const toggleMode = () => {
    const next = mode === "guide" ? "act" : "guide";
    setMode(next);
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ event: "set_mode", mode: next }));
    }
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
        gap: "6px",
        height: "52px",
        margin: "6px",
        padding: "0 12px",
        borderRadius: "999px",
        background: "rgba(18, 18, 22, 0.92)",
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
          fontSize: "12px",
          whiteSpace: "nowrap",
          color: connected ? "#4ade80" : "#facc15",
        }}
      >
        ● MyDive
      </span>
      <button
        onClick={toggleMode}
        title="Click to switch between Guide (confirm) and Act (instant)"
        style={{
          background: mode === "act" ? "#7c3aed" : "rgba(255,255,255,0.12)",
          color: "#fff",
          border: "none",
          borderRadius: "999px",
          padding: "4px 8px",
          fontWeight: 600,
          fontSize: "11px",
          cursor: "pointer",
          whiteSpace: "nowrap",
        }}
      >
        {mode === "act" ? "Act" : "Guide"}
      </button>
      <input
        type="text"
        value={input}
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && sendCommand()}
        placeholder={
          connected
            ? status === "Ready"
              ? "Ask MyDive + Enter..."
              : status
            : "Waiting for backend..."
        }
        style={{
          flex: 1,
          minWidth: 0,
          background: "rgba(255,255,255,0.08)",
          border: "none",
          borderRadius: "8px",
          padding: "6px 8px",
          color: "#fff",
          outline: "none",
          fontSize: "12px",
        }}
      />
      {pending && (
        <button
          onClick={triggerConfirm}
          title="Execute pending action (or press Enter)"
          style={{
            background: "#22c55e",
            color: "#052e16",
            border: "none",
            borderRadius: "999px",
            padding: "5px 10px",
            fontWeight: 700,
            fontSize: "12px",
            cursor: "pointer",
          }}
        >
          Go
        </button>
      )}
      <button
        onClick={triggerStop}
        style={{
          background: "#f59e0b",
          color: "#111",
          border: "none",
          borderRadius: "999px",
          padding: "5px 9px",
          fontWeight: 700,
          fontSize: "11px",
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
          width: "24px",
          height: "24px",
          fontWeight: 700,
          cursor: "pointer",
          flexShrink: 0,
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