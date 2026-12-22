/** A button label that rolls up on hover: the word leaves through the top while its twin arrives from below. */
export default function Roll({ children }: { children: string }) {
  return (
    <span className="roll">
      <span>{children}</span>
      <span aria-hidden="true">{children}</span>
    </span>
  )
}
