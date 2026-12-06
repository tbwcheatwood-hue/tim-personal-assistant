import React, { useRef, useState } from "react";

interface ResizeHandleProps {
  target: "rail" | "inspector";
  containerRef: React.RefObject<HTMLDivElement | null>;
  currentWidth: number;
  min: number;
  max: number;
  onCommit: (width: number) => void;
}

export const ResizeHandle: React.FC<ResizeHandleProps> = React.memo(
  ({ target, containerRef, currentWidth, min, max, onCommit }) => {
    const [dragging, setDragging] = useState(false);
    const rafRef = useRef<number | null>(null);
    const latestWidthRef = useRef(currentWidth);

    const cssVarName = target === "rail" ? "--rail-width" : "--inspector-width";

    const applyWidth = (px: number) => {
      const clamped = Math.min(max, Math.max(min, Math.round(px)));
      latestWidthRef.current = clamped;
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
      }
      rafRef.current = requestAnimationFrame(() => {
        containerRef.current?.style.setProperty(cssVarName, `${clamped}px`);
        rafRef.current = null;
      });
      return clamped;
    };

    const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
      e.preventDefault();
      const startX = e.clientX;
      const startWidth = currentWidth;
      setDragging(true);
      latestWidthRef.current = startWidth;

      const onMove = (ev: PointerEvent) => {
        const delta = ev.clientX - startX;
        const next = target === "rail" ? startWidth + delta : startWidth - delta;
        applyWidth(next);
      };

      const onUp = () => {
        setDragging(false);
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        onCommit(latestWidthRef.current);
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    };

    const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
      const step = e.shiftKey ? 24 : 12;
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        const next = target === "rail" ? currentWidth - step : currentWidth + step;
        const committed = applyWidth(next);
        onCommit(committed);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        const next = target === "rail" ? currentWidth + step : currentWidth - step;
        const committed = applyWidth(next);
        onCommit(committed);
      }
    };

    return (
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={target === "rail" ? "Resize navigation rail" : "Resize inspector pane"}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={currentWidth}
        tabIndex={0}
        data-testid={`resize-handle-${target}`}
        className={`resize-handle ${dragging ? "dragging" : ""}`}
        onPointerDown={handlePointerDown}
        onKeyDown={handleKeyDown}
      />
    );
  }
);

ResizeHandle.displayName = "ResizeHandle";
