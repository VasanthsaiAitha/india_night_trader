import type { ComponentPropsWithoutRef, ReactNode } from 'react';
import './controls.css';

type InputFieldProps = ComponentPropsWithoutRef<'input'> & { label: ReactNode };

export function InputField({ label, className, ...props }: InputFieldProps) {
  return (
    <label className="ui-input-field">
      {label}
      <input {...props} className={className ? `ui-input ${className}` : 'ui-input'} />
    </label>
  );
}
