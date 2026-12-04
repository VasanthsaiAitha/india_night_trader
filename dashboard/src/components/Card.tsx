import { useId, type ReactNode } from 'react';
import './report.css';

type CardProps = { children: ReactNode } & (
  { title: string; label?: never } | { title?: never; label: string }
);

export function Card({ title, label, children }: CardProps) {
  const heading = useId();
  return (
    <section className="ui-card" aria-labelledby={title ? heading : undefined} aria-label={label}>
      {title && <h2 id={heading}>{title}</h2>}
      {children}
    </section>
  );
}
