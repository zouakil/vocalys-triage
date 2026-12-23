/** Vocalys mark: a V made of sound bars. Bars follow the text colour. */
export const SLOGAN = "Le bon soin, au bon moment.";

export function Logo({ size = 24, className = "" }: { size?: number; className?: string }) {
  return <svg viewBox="0 0 120 120" width={size} height={size} className={className} aria-hidden="true">
    <path d="M12 20v22M31 32v34M50 56v36M70 56v36M89 32v34M108 20v22" fill="none" stroke="currentColor" strokeWidth="12" strokeLinecap="round" />
    <circle cx="60" cy="24" r="10" fill="#e4574c" /></svg>;
}
