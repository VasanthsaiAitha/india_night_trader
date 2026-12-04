import type { ComponentPropsWithoutRef } from 'react';
import './controls.css';

export function Button({ type = 'button', className, ...props }: ComponentPropsWithoutRef<'button'>) {
  return <button {...props} type={type} className={className ? `ui-button ${className}` : 'ui-button'} />;
}
