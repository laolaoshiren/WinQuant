import type { ReactNode } from 'react';

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center text-center py-7 px-5 gap-1.5">
      {icon && (
        <div
          className="w-10 h-10 rounded-xl flex items-center justify-center mb-1"
          style={{
            backgroundColor: 'var(--bg-subtle)',
            color: 'var(--text-muted)',
          }}
        >
          {icon}
        </div>
      )}
      <div className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
        {title}
      </div>
      {description && (
        <p className="text-xs max-w-sm leading-relaxed" style={{ color: 'var(--text-muted)' }}>
          {description}
        </p>
      )}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}
