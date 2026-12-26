export function Failure({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="notice error" role="alert">
      <p>{message}</p>
      <button type="button" onClick={retry}>
        Try again
      </button>
    </div>
  );
}
