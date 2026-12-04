import type { ComponentPropsWithoutRef } from 'react';
import './Select.css';

export function Select({ className, ...props }: ComponentPropsWithoutRef<'select'>) {
  return <select {...props} className={className ? `dashboard-select ${className}` : 'dashboard-select'} />;
}
