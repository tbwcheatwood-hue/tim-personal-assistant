import React from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import { QuickSummonBar } from "./components/QuickSummonBar";
import "./styles/tokens.css";
import "./styles.css";

const isQuickSummon =
  typeof window !== "undefined" &&
  new URLSearchParams(window.location.search).get("window") === "quick-summon";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    {isQuickSummon ? <QuickSummonBar /> : <App />}
  </React.StrictMode>
);
