import "./App.css";
import { useEffect, useRef } from "react";
import { invoke } from "@tauri-apps/api/core";

function PillView() {
  return (
    <div
      data-tauri-drag-region
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        height: "52px",
        margin: "6px",
        padding: "0 16px",
        borderRadius: "999px",
        background: "rgba(18, 18, 22, 0.9)",
        border: "1px solid rgba(255, 255, 255, 0.15)",
        color: "#fff",
        boxShadow: "0 8px 24px rgba(0,0,0,0.35)",
        cursor: "grab",
      }}
    >
      <span data-tauri-drag-region style={{ fontWeight: 600, fontSize: "14px" }}>
        ● MyDive
      </span>
      <input
        type="text"
        placeholder="Ask or command..."
        style={{
          flex: 1,
          margin: "0 12px",
          background: "rgba(255,255,255,0.08)",
          border: "none",
          borderRadius: "8px",
          padding: "6px 10px",
          color: "#fff",
          outline: "none",
        }}
      />
      <button
        onClick={() => invoke("quit_app")}
        style={{
          background: "#ef4444",
          color: "#fff",
          border: "none",
          borderRadius: "999px",
          padding: "6px 12px",
          fontWeight: 600,
          cursor: "pointer",
        }}
      >
        Quit
      </button>
    </div>
  );
}

function OverlayView() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.beginPath();
    ctx.arc(150, 150, 36, 0, Math.PI * 2);
    ctx.strokeStyle = "#3b82f6";
    ctx.lineWidth = 4;
    ctx.stroke();

    ctx.fillStyle = "rgba(18, 18, 22, 0.85)";
    ctx.fillRect(198, 132, 175, 34);
    ctx.fillStyle = "#ffffff";
    ctx.font = "14px system-ui";
    ctx.fillText("MyDive Overlay OK!", 210, 154);
  }, []);

  return <canvas ref={canvasRef} style={{ width: "100vw", height: "100vh", display: "block" }} />;
}

export default function App() {
  const view = new URLSearchParams(window.location.search).get("view");
  return view === "overlay" ? <OverlayView /> : <PillView />;
}
