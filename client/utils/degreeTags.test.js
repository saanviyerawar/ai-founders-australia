import assert from 'node:assert/strict'
import test from 'node:test'
import { replaceDegreeTag } from './degreeTags.js'

test('switching Bachelor to Masters removes the previous degree', () => {
    const tags = replaceDegreeTag(['Current Founder', 'Bachelor'], 'Masters')
    assert.deepEqual(tags, ['Current Founder', 'Masters'])
})

test('clearing a degree preserves unrelated tags', () => {
    assert.deepEqual(replaceDegreeTag(['AI Founder', 'PhD'], ''), ['AI Founder'])
})

test('repeated degree changes never accumulate or duplicate degrees', () => {
    let tags = ['Current Founder']
    for (const degree of ['Bachelor', 'Masters', 'PhD', 'PhD']) {
        tags = replaceDegreeTag(tags, degree)
    }
    assert.deepEqual(tags, ['Current Founder', 'PhD'])
})
