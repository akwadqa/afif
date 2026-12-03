import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { uploadPrivateFile } from './fileUpload'

vi.mock('@/composables/useLanguage', () => ({ useLanguage: () => ({ t: key => key }) }))

describe('uploadPrivateFile', () => {
  let sentBody

  beforeEach(() => {
    sentBody = null
    vi.stubGlobal('window', { location: { hostname: 'afif.test' } })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url, options) => {
        sentBody = options.body
        return { ok: true, json: async () => ({ message: { file_url: '/private/files/a.pdf' } }) }
      }),
    )
  })

  afterEach(() => vi.unstubAllGlobals())

  it('uploads the file as private and keeps the attach fields', async () => {
    const url = await uploadPrivateFile(new File(['x'], 'a.pdf'), { doctype: 'Beneficiaries Registration', fieldname: 'qid' })

    expect(url).toBe('/private/files/a.pdf')
    expect(sentBody.get('is_private')).toBe('1')
    expect(sentBody.get('doctype')).toBe('Beneficiaries Registration')
    expect(sentBody.get('fieldname')).toBe('qid')
  })

  it('cannot be made public by the caller', async () => {
    await uploadPrivateFile(new File(['x'], 'a.pdf'), { is_private: '0' })

    expect(sentBody.get('is_private')).toBe('1')
  })
})
