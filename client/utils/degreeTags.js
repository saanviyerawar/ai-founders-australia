export const degreeTags = ['Bachelor', 'Masters', 'PhD']

export function replaceDegreeTag(tags, degree) {
    const remaining = tags.filter((tag) => !degreeTags.includes(tag))
    return degree ? [...remaining, degree] : remaining
}
