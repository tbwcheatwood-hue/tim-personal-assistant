import React from "react";

interface MechanicalSwitchProps {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
  variant?: "default" | "accent" | "danger";
  testId?: string;
  compact?: boolean;
  spread?: boolean;
}

export const MechanicalSwitch: React.FC<MechanicalSwitchProps> = React.memo(
  ({
    checked,
    onChange,
    label,
    description,
    disabled = false,
    variant = "default",
    testId,
    compact = false,
    spread = false
  }) => {
    const variantClass =
      variant === "danger"
        ? "variant-danger"
        : variant === "accent"
          ? "variant-accent"
          : "";

    return (
      <div className={`mech-switch-wrap ${spread ? "spread" : ""}`}>
        {spread || !compact ? (
          <div className="mech-switch-label-group">
            <span className="mech-switch-label">{label}</span>
            {description ? <span className="mech-switch-desc">{description}</span> : null}
          </div>
        ) : null}
        <button
          type="button"
          role="switch"
          aria-checked={checked}
          aria-label={label}
          disabled={disabled}
          data-testid={testId}
          className={`mech-switch ${variantClass}`}
          onClick={() => onChange(!checked)}
        >
          <span className="mech-switch-thumb" aria-hidden="true" />
        </button>
      </div>
    );
  }
);

MechanicalSwitch.displayName = "MechanicalSwitch";
