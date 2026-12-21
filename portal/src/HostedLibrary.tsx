import PublishedIndex, {type IndexProps} from './PublishedIndex'

export const supportsEntry = true

export default function HostedLibrary(props:IndexProps) {
  return <PublishedIndex {...props} library={true}/>
}
