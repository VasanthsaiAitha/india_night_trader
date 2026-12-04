import type { ReactNode } from 'react';
import './report.css';

export function Metric({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return <div className="ui-metric"><dt>{label}</dt><dd className={className}>{children}</dd></div>;
}
