import { createContext, useContext } from 'react'

const artwork = import.meta.glob<string>('./art/bot*.svg', {
  query: '?url',
  import: 'default',
  eager: true,
})
export const Looks = createContext<number[]>([])
export const styles = ['Robot', 'Headset', 'Cap', 'Fox']
export function Portrait({
  id,
  variant,
  width,
}: {
  id: number
  variant?: number
  width?: number | string
}) {
  const looks = useContext(Looks)
  const style = variant ?? looks[id] ?? 0
  const file = `./art/bot${id % 3}${style ? '-' + style : ''}.svg`
  return <img data-look={styles[style]} width={width} alt="" src={artwork[file]} />
}
