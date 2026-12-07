import { USING_CARTO } from '../lib/basemap'

const link = 'transition-colors hover:text-text hover:underline'

export function Footer() {
  return (
    <footer className="flex h-9 shrink-0 items-center justify-between gap-3 border-t border-border bg-panel/95 px-4 text-[10px] text-muted sm:px-5 sm:text-[11px]">
      <p className="truncate">
        Data:{' '}
        <a className={link} href="https://opensky-network.org" target="_blank" rel="noreferrer">
          The OpenSky Network
        </a>
        {USING_CARTO ? (
          <>
            {' '}
            · Map ©{' '}
            <a
              className={link}
              href="https://carto.com/attributions"
              target="_blank"
              rel="noreferrer"
            >
              CARTO
            </a>{' '}
            ©{' '}
            <a
              className={link}
              href="https://www.openstreetmap.org/copyright"
              target="_blank"
              rel="noreferrer"
            >
              OpenStreetMap
            </a>
          </>
        ) : (
          <>
            {' '}
            · Map ©{' '}
            <a
              className={link}
              href="https://www.openstreetmap.org/copyright"
              target="_blank"
              rel="noreferrer"
            >
              OpenStreetMap
            </a>{' '}
            contributors · Basemap{' '}
            <a className={link} href="https://openfreemap.org" target="_blank" rel="noreferrer">
              OpenFreeMap
            </a>
          </>
        )}
      </p>
      <p className="hidden shrink-0 text-muted/80 sm:block">Non-commercial use only</p>
    </footer>
  )
}
