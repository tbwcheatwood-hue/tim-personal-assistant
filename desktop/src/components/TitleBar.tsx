import React, { useEffect, useState } from "react";
import { Command, CopyCheck, Flame, Minus, Square, X } from "lucide-react";
import { layoutStore } from "../stores/layoutStore";
import {
  closeWindow,
  isWindowMaximized,
  minimizeWindow,
  startWindowDragging,
  toggleMaximizeWindow
} from "../windowChrome";

export const TitleBar: React.FC = React.memo(() => {
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    void isWindowMaximized().then(setMaximized);
  }, []);

  return (
    <header className="titlebar" data-testid="custom-titlebar">
      <div
        className="titlebar-drag"
        data-tauri-drag-region=""
        onMouseDown={(e) => {
          if (e.button === 0 && e.detail === 1) {
            void startWindowDragging();
          }
        }}
        onDoubleClick={() => {
          void toggleMaximizeWindow().then(setMaximized);
        }}
      >
        <Flame size={15} className="titlebar-mark-flame" aria-hidden="true" data-testid="titlebar-campfire-icon" />
        <span className="titlebar-title" data-tauri-drag-region="">
          Tim Personal Assistant
        </span>
      </div>

      <button
        type="button"
        className="titlebar-cmd-btn"
        onClick={() => layoutStore.setCommandPaletteOpen(true)}
        aria-label="Open Command Palette"
      >
        <Command size={12} aria-hidden="true" />
        <span>Command Palette</span>
        <kbd>Ctrl+K</kbd>
      </button>

      <div className="titlebar-controls">
        <button
          type="button"
          className="titlebar-win-btn"
          aria-label="Minimize window"
          onClick={() => void minimizeWindow()}
        >
          <Minus size={14} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="titlebar-win-btn"
          aria-label={maximized ? "Restore window" : "Maximize window"}
          onClick={() => void toggleMaximizeWindow().then(setMaximized)}
        >
          {maximized ? <CopyCheck size={13} aria-hidden="true" /> : <Square size={12} aria-hidden="true" />}
        </button>
        <button
          type="button"
          className="titlebar-win-btn close"
          aria-label="Close window"
          onClick={() => void closeWindow()}
        >
          <X size={14} aria-hidden="true" />
        </button>
      </div>
    </header>
  );
});

TitleBar.displayName = "TitleBar";
