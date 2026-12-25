// Long tool output is cut to two lines until it is opened.
export function JobError({ text }: { text: string }) {
  if (text.length <= 140) return <p className="job-error">{text}</p>
  return <details className="job-error"><summary>{text}</summary></details>
}
