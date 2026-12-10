const backgrounds = ['#8faee0', '#97d3d7', '#efbc9f', '#a4c7b3', '#aeabdb', '#a4bad8', '#d6abc3']
const jackets = ['#2b4569', '#2f6170', '#534671', '#4f6072', '#384762', '#354d53']
const skinTones = ['#efb899', '#e5a782', '#f5c6a8', '#bd8264', '#e9b396']
const hairColors = ['#172438', '#262b3b', '#43332e', '#223348', '#4e586d']
const styles = [
  'M19 29V24c0-8 6-13 13-13 6 0 11 3 13 8 2 4 1 8-1 13l-3-8c-5 0-10-2-12-5-2 3-6 6-9 7l-1 3Z',
  'M17 29c-2-8 1-16 8-19 5-2 9-1 11 1 6-1 10 3 10 9 0 6-2 8-4 13l-2-9c-6 0-10-2-13-4-2 2-5 4-8 4l-2 5Z',
  'M17 33c-2-5-1-11 2-15 3-5 8-8 14-8 7 0 12 4 14 11 2 7 1 14-2 19l-4 3 1-18c-9 0-12-3-14-5-2 3-6 5-9 7v11l-2-5Z',
  'M19 30c-2-5-2-10 1-14 2-4 7-6 12-6 7-1 14 4 15 10 1 4 0 7-2 11l-3-8c-4 0-8-2-10-4-3 3-7 4-11 5l-2 6Z',
  'M17 30c-1-3-1-7 1-11-2-2-2-7 1-9 3-2 7 0 8 1 3-1 8-2 14 1 5 2 8 6 8 11 0 4-2 7-4 9l-2-8c-6 1-13-2-16-5-1 4-4 7-7 7l-3 4Z',
  'M15 28c0-8 3-14 8-17 6-3 13-2 18 2 7 5 9 16 5 26l-4 5v-7l1-12c-6 0-11-4-14-8-1 6-6 10-10 12l1 12c-4-3-6-7-5-13Z',
]

function portraitIndex(identity: string) {
  let hash = 2166136261
  for (let index = 0; index < identity.length; index += 1) {
    hash = Math.imul(hash ^ identity.charCodeAt(index), 16777619)
  }
  return hash >>> 0
}

export function Portrait({ identity }: { identity: string }) {
  const hash = portraitIndex(identity)
  const shape = (hash >>> 3) % styles.length
  const skin = skinTones[(hash >>> 7) % skinTones.length]
  const hair = hairColors[(hash >>> 11) % hairColors.length]
  const jacket = jackets[(hash >>> 15) % jackets.length]
  const longHair = shape === 2 || shape === 5
  const glasses = (hash >>> 19) % 3 === 0

  return (
    <svg viewBox="0 0 64 64" fill="none" aria-hidden="true" focusable="false">
      <path d="M0 0h64v64H0z" fill={backgrounds[hash % backgrounds.length]} />
      <circle cx="42" cy="20" r="24" fill="#f0f7ff" opacity=".14" />
      {longHair && <path d="M19 20c-4 6-2 14-5 19-3 5 1 12 8 11l19-1c7 0 10-6 7-12-2-3 0-10-3-15L19 20Z" fill={hair} />}
      <path d="M6 64c1-9 8-14 18-17h16c10 3 17 8 18 17H6Z" fill={jacket} />
      <path d="M27 39h10v10l-5 5-5-5V39Z" fill={skin} />
      <path d="M25 46l7 7 7-7 3 2-5 9-5-3-5 3-5-9 3-2Z" fill="#e7f0f9" />
      <path d="M20 25c0-8 5-11 12-11 8 0 13 4 13 12v6c0 8-6 14-13 14-6 0-12-6-12-14v-7Z" fill={skin} />
      <ellipse cx="20" cy="32" rx="3.25" ry="4" fill={skin} />
      <path d={styles[shape]} fill={hair} />
      <path d="M27 30h.1m10.9 0h.1" stroke="#1d293b" strokeWidth="2" strokeLinecap="round" />
      <path d="M33 31.5l-1.2 3h1.5M30 38c1.4 1 3 .9 4.5-.1" stroke="#673c35" strokeOpacity=".7" strokeWidth=".85" strokeLinecap="round" strokeLinejoin="round" />
      {glasses && <path d="M22.5 28h8v4h-8zm12 0h8v4h-8zm-4 1h4" stroke="#29384e" strokeWidth="1.15" strokeLinejoin="round" />}
      {shape === 4 && !glasses && <path d="M24 37c2 4 4 8 9 8s8-3 9-7c-3 3-5 2-9 2s-6 0-9-3Z" fill={hair} />}
    </svg>
  )
}

export function RoundtableArt() {
  return (
    <div className="roundtable-art" aria-hidden="true">
      <svg viewBox="0 0 440 200" className="roundtable-orbit" fill="none">
        <ellipse cx="220" cy="153" rx="200" ry="34" />
        <ellipse cx="220" cy="153" rx="160" ry="24" />
        <path d="M20 153c0 19 89.5 34 200 34s200-15 200-34" />
      </svg>
      <span className="table-speaker table-speaker-left"><Portrait identity="roundtable-left" /></span>
      <span className="table-speaker table-speaker-center"><Portrait identity="roundtable-center" /></span>
      <span className="table-speaker table-speaker-right"><Portrait identity="roundtable-right" /></span>
      <span className="speech-mark speech-mark-left"><i /><i /><i /></span>
      <span className="speech-mark speech-mark-right"><i /><i /><i /></span>
    </div>
  )
}
