import PublishedIndex, {type IndexProps} from './PublishedIndex'

export const supportsEntry = true

export default function HostedTimeline(props:IndexProps) {
  return <PublishedIndex {...props} library={false}/>
}
