import type { ReactNode } from 'react';
import './report.css';

export function DataTable({ columns, children }: { columns: readonly string[]; children: ReactNode }) {
  return (
    <table className="ui-data-table">
      <thead><tr>{columns.map(column => <th key={column} scope="col">{column}</th>)}</tr></thead>
      <tbody>{children}</tbody>
    </table>
  );
}
