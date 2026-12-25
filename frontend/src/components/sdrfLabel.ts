export const sdrfLabel = (column: string) => column.replace(/^(characteristics|comment|factor value)\[(.*)\]$/i, '$2')
