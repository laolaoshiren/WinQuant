import { useEffect, useId, useRef, useState } from 'react';
import { AlertTriangle, ShieldAlert, X } from 'lucide-react';
import { useI18n } from '@/i18n';

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  tone?: 'danger' | 'warning' | 'info';
  confirmLabel?: string;
  cancelLabel?: string;
  requiredPhrase?: string;
  phraseHint?: string;
  extraCheckboxLabel?: string;
  extraCheckboxDefault?: boolean;
  busy?: boolean;
  onConfirm: (opts: { phrase: string; checkboxChecked: boolean }) => void | Promise<void>;
  onCancel: () => void;
}

/**
 * Native HTML `<dialog>` macOS Liquid Glass Sheet for high-risk trading confirmations.
 * Uses `showModal()`, native top-layer backdrop scroll lock (`overscroll-behavior: contain`),
 * and puts `autoFocus` strictly on the safe Cancel button.
 */
export function ConfirmDialog({
  open,
  title,
  description,
  tone = 'danger',
  confirmLabel,
  cancelLabel,
  requiredPhrase,
  phraseHint,
  extraCheckboxLabel,
  extraCheckboxDefault = true,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const { t } = useI18n();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);
  const titleId = useId();
  const [phrase, setPhrase] = useState('');
  const [checkboxChecked, setCheckboxChecked] = useState(extraCheckboxDefault);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      setPhrase('');
      setCheckboxChecked(extraCheckboxDefault);
      if (!dialog.open) {
        if (typeof dialog.showModal === 'function') {
          dialog.showModal();
        } else {
          dialog.setAttribute('open', '');
        }
      }
      queueMicrotask(() => {
        cancelBtnRef.current?.focus();
      });
    } else if (dialog.open) {
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }
  }, [open, extraCheckboxDefault]);

  const phraseSatisfied = !requiredPhrase || phrase.trim() === requiredPhrase;

  const accentColor =
    tone === 'danger'
      ? 'var(--sem-red)'
      : tone === 'warning'
        ? 'var(--sem-amber)'
        : 'var(--accent-primary)';

  const resolvedCancel = cancelLabel ?? t.dialogs.cancel;
  const resolvedConfirm = confirmLabel ?? t.dialogs.killConfirm;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current && !busy) {
          onCancel();
        }
      }}
    >
      <div className="p-6 space-y-5">
        {/* Header */}
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3.5">
            <div
              className="w-11 h-11 rounded-2xl flex items-center justify-center shrink-0"
              style={{
                backgroundColor: `color-mix(in srgb, ${accentColor} 15%, transparent)`,
                color: accentColor,
              }}
            >
              {tone === 'danger' ? (
                <ShieldAlert size={22} strokeWidth={1.8} />
              ) : (
                <AlertTriangle size={22} strokeWidth={1.8} />
              )}
            </div>
            <div>
              <h2 id={titleId} className="text-[16px] font-semibold tracking-tight">
                {title}
              </h2>
              <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                {t.dialogs.guardSubtitle}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            aria-label={t.dialogs.close}
            className="w-7 h-7 rounded-full flex items-center justify-center cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-muted)' }}
          >
            <X size={15} strokeWidth={1.8} />
          </button>
        </div>

        {/* Body */}
        <div className="space-y-4">
          <p className="text-[13px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
            {description}
          </p>

          {extraCheckboxLabel && (
            <label className="surface-subtle flex items-center gap-3 px-4 py-3 text-xs cursor-pointer select-none">
              <input
                type="checkbox"
                checked={checkboxChecked}
                onChange={(e) => setCheckboxChecked(e.target.checked)}
                className="w-4 h-4 rounded accent-[var(--accent-primary)]"
              />
              <span style={{ color: 'var(--text-primary)' }}>{extraCheckboxLabel}</span>
            </label>
          )}

          {requiredPhrase && (
            <div className="space-y-2">
              <label className="block text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                {phraseHint ?? requiredPhrase}
              </label>
              <input
                type="text"
                value={phrase}
                onChange={(e) => setPhrase(e.target.value)}
                placeholder={requiredPhrase}
                autoComplete="off"
                spellCheck={false}
                className="input-field font-mono-num w-full uppercase tracking-wider"
              />
            </div>
          )}
        </div>

        {/* Apple Pill Footer */}
        <div className="flex items-center justify-end gap-2.5 pt-1">
          <button
            ref={cancelBtnRef}
            type="button"
            autoFocus
            disabled={busy}
            onClick={onCancel}
            className="btn-secondary px-5 py-2.5 text-xs cursor-pointer"
          >
            {resolvedCancel}
          </button>
          <button
            type="button"
            disabled={busy || !phraseSatisfied}
            onClick={() => onConfirm({ phrase: phrase.trim(), checkboxChecked })}
            className={
              tone === 'info'
                ? 'btn-primary px-5 py-2.5 text-xs cursor-pointer'
                : 'px-5 py-2.5 rounded-full text-xs font-semibold cursor-pointer transition-all active:scale-[0.97] disabled:opacity-40 disabled:cursor-not-allowed'
            }
            style={
              tone === 'info'
                ? undefined
                : {
                    backgroundColor: accentColor,
                    color: tone === 'warning' ? '#0d0e12' : '#ffffff',
                  }
            }
          >
            {busy ? t.dialogs.executing : resolvedConfirm}
          </button>
        </div>
      </div>
    </dialog>
  );
}
