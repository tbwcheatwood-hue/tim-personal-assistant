import React from "react";
import {
  layoutStore,
  type ThemePreset,
  type UiScale,
  useLayoutSelector
} from "../../stores/layoutStore";
import { MechanicalSwitch } from "../MechanicalSwitch";

const THEME_OPTIONS: Array<{ id: ThemePreset; title: string; subtitle: string }> = [
  {
    id: "lavender-olive-copper",
    title: "Lavender-Olive & Copper",
    subtitle: "#0B0C0E canvas, #B8A1E3 lavender, #7D8E5A olive, #C87D55 focus"
  },
  {
    id: "copper-slate",
    title: "Copper-Slate",
    subtitle: "Slate-black canvas, steel surfaces, warm copper primary, amber/teal"
  },
  {
    id: "high-contrast-mono",
    title: "High-Contrast Mono",
    subtitle: "Pure black/white surfaces with stark semantic status colors"
  }
];

const SCALE_OPTIONS: UiScale[] = [90, 100, 115, 130];

export const AppearanceTab: React.FC = () => {
  const theme = useLayoutSelector((s) => s.theme);
  const uiScale = useLayoutSelector((s) => s.uiScale);
  const customTitlebar = useLayoutSelector((s) => s.customTitlebar);

  return (
    <>
      <h3>Workstation Theme &amp; UI Scale</h3>
      <div className="theme-preset-grid">
        {THEME_OPTIONS.map((opt) => (
          <button
            key={opt.id}
            type="button"
            className={`theme-preset-btn ${theme === opt.id ? "active" : ""}`}
            data-testid={`theme-btn-${opt.id}`}
            onClick={() => layoutStore.setTheme(opt.id)}
          >
            <strong>{opt.title}</strong>
            <span className="muted-note">{opt.subtitle}</span>
          </button>
        ))}
      </div>

      <div className="settings-grid">
        <label className="settings-field">
          <span>Active Theme Preset</span>
          <select
            className="select-input"
            value={theme}
            data-testid="theme-preset-select"
            onChange={(e) => layoutStore.setTheme(e.target.value as ThemePreset)}
          >
            {THEME_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.title}
              </option>
            ))}
          </select>
        </label>

        <div className="settings-field">
          <span>UI Scale ({uiScale}%)</span>
          <div className="scale-segment">
            {SCALE_OPTIONS.map((scale) => (
              <button
                key={scale}
                type="button"
                className={`btn btn-sm ${uiScale === scale ? "btn-primary" : ""}`}
                data-testid={`ui-scale-${scale}`}
                onClick={() => layoutStore.setUiScale(scale)}
              >
                {scale}%
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="settings-toggle-list">
        <MechanicalSwitch
          label="Custom Frameless Titlebar"
          description="Disable to fall back to native OS window borders and titlebar"
          checked={customTitlebar}
          spread
          variant="accent"
          testId="toggle-custom-titlebar"
          onChange={(next) => layoutStore.setCustomTitlebar(next)}
        />
      </div>

      <div className="action-row">
        <button
          type="button"
          className="btn"
          data-testid="settings-reset-layout-btn"
          onClick={() => layoutStore.resetLayout()}
        >
          Reset Workspace Layout
        </button>
      </div>
    </>
  );
};
