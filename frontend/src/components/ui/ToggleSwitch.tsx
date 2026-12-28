export interface ToggleSwitchProps {
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  ariaLabel: string;
  size?: 'sm' | 'md';
}

/**
 * Authentic iOS / macOS tactile toggle switch with Apple Spring Green (#30D158 / #34C759)
 * and spring-physics thumb translation.
 */
export function ToggleSwitch({
  checked,
  disabled = false,
  onChange,
  ariaLabel,
  size = 'md',
}: ToggleSwitchProps) {
  const trackCls = size === 'sm' ? 'w-9 h-[22px]' : 'w-[46px] h-[28px]';
  const thumbCls = size === 'sm' ? 'w-[18px] h-[18px]' : 'w-[24px] h-[24px]';
  const translate =
    size === 'sm'
      ? checked
        ? 'translate-x-[16px]'
        : 'translate-x-[2px]'
      : checked
        ? 'translate-x-[20px]'
        : 'translate-x-[2px]';

  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex items-center rounded-full shrink-0 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${trackCls}`}
      style={{
        backgroundColor: checked ? 'var(--sem-green)' : 'var(--bg-segment)',
        border: checked ? '1px solid transparent' : '1px solid var(--border-subtle)',
        boxShadow: checked
          ? 'inset 0 1px 2px rgba(0, 0, 0, 0.12)'
          : 'inset 0 1px 2px rgba(0, 0, 0, 0.14)',
        transition: 'background-color 220ms cubic-bezier(0.22, 1, 0.36, 1)',
      }}
    >
      <span
        className={`inline-block rounded-full bg-white ${thumbCls} ${translate}`}
        style={{
          boxShadow: '0 2px 5px rgba(0, 0, 0, 0.24), 0 0.5px 1px rgba(0, 0, 0, 0.12)',
          transition: 'transform 260ms cubic-bezier(0.22, 1, 0.36, 1)',
        }}
      />
    </button>
  );
}
