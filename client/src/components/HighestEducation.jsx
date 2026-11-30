import { degreeTags } from '../../utils/degreeTags'

export default function HighestDegree({ value, onChange }) {
    return (
        <select 
            className="form-select" 
            id="search-degree" 
            value={value}
            onChange={(e) => onChange(e.target.value)}
        >
            <option value="">All</option>
            {degreeTags.map((degree) => (
                <option key={degree} value={degree}>{degree}</option>
            ))}
        </select>
    )
}
