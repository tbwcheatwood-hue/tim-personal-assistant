import React, { useEffect, useState } from "react";

interface ExpiryCountdownProps {
  expiresAt: string;
  isExpired: boolean;
}

function formatRemaining(ms: number): string {
  if (ms <= 0) return "EXPIRED";
  const totalSec = Math.ceil(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    const remMins = mins % 60;
    return `${hrs}h ${remMins}m`;
  }
  if (mins > 0) return `${mins}m ${String(secs).padStart(2, "0")}s`;
  return `${secs}s`;
}

export const ExpiryCountdown: React.FC<ExpiryCountdownProps> = React.memo(
  ({ expiresAt, isExpired }) => {
    const [nowMs, setNowMs] = useState(() => Date.now());

    useEffect(() => {
      if (isExpired) return;
      const id = window.setInterval(() => {
        setNowMs(Date.now());
      }, 1000);
      return () => window.clearInterval(id);
    }, [expiresAt, isExpired]);

    const parsed = Date.parse(expiresAt);
    const remainingMs = Number.isFinite(parsed) ? parsed - nowMs : 0;
    const expired = isExpired || (Number.isFinite(parsed) && remainingMs <= 0);

    return (
      <span
        className={`badge ${expired ? "badge-unavailable" : "badge-stale"}`}
        data-testid="expiry-countdown"
        title={`Expires at ${expiresAt}`}
      >
        {expired ? "EXPIRED" : `Expires in ${formatRemaining(remainingMs)}`}
      </span>
    );
  }
);

ExpiryCountdown.displayName = "ExpiryCountdown";
