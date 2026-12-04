import type { ReactNode } from 'react';
import './controls.css';

export function FieldGroup({ title, children }: { title: string; children: ReactNode }) {
  return <fieldset className="ui-field-group"><legend>{title}</legend>{children}</fieldset>;
}
