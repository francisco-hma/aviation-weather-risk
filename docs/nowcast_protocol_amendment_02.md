# Amendment A2 to the phase 8 nowcasting protocol (2026-12-07)

Amends `docs/nowcast_protocol.md` as sealed on 2026-12-07, which stays byte for byte unchanged, amendment A1
(`docs/nowcast_protocol_amendment_01.md`, sealed the same day), also unchanged, and the matching conditions of the
approved plan. It is a dated amendment under section 19. Decided by the author.

**State of the evidence when it was decided.** No phase-8 nowcasting model and no reference mapping had been fitted,
no phase-8 prediction had been scored, no label of 2025 or later had been read by phase-8 code, and neither the
rehearsal nor any live phase-8 emission had started.

## A2.1 Sectigo replaces freetsa.org as the second time-stamping authority

freetsa.org rejected the requests made to it on 2026-12-07 and no stamp of it was obtained for phase 8. The second
authority of phase 8 is now **Sectigo** (`http://timestamp.sectigo.com`). DigiCert stays as the other one.

- Wherever the sealed protocol, A1 or the plan name freetsa.org, or say "both" or "two" time-stamping authorities, the
  two are DigiCert and Sectigo: the stamps of emissions, their retries and deadlines and the daily index (section
  15.2), the rehearsal and day 0 (section 15.3), and the two stamps of section 19. The author authorised Sectigo in
  writing on 2026-12-07, after G1 and on the same terms (it receives hashes only); the G1 record is not rewritten.
- Nothing else changes: how many stamps each object needs, when, and what counts as confirmatory stay as written. As
  in A1.2, the pre-registration and A1 remain valid with their DigiCert stamp. Instead of the late freetsa stamp
  announced there, a Sectigo stamp of each is added, recorded as late with its own genTime; its absence blocks
  nothing.
- No freetsa stamp is requested for phase 8 from now on. The receipts of earlier phases are not touched.
- **Chain.** A Sectigo response is accepted only if it verifies against the trust anchor "USERTrust RSA Certification
  Authority" through the intermediates "Sectigo Public Time Stamping CA R41" and "Sectigo Public Time Stamping Root
  R46". The seal of this amendment adds the two chain files to `tsa/` of the receipts repository
  (`sectigo-cacert.pem`, `sectigo-chain.pem`); their SHA-256 are in the A2 manifest and, before the rehearsal, in
  `results/phase8/receipts_config.json`. On 2026-12-07 a response of Sectigo over the pre-registration manifest
  verified against these two files with OpenSSL 3.6.2; it is the late stamp sealed with this amendment.
- **Stated limitation:** LibreSSL 3.3.6, shipped with macOS 14.2, rejects that same response (signing-certificate
  attribute); verification uses OpenSSL 3.

## A2.2 Verifying stamps later

This holds for both authorities. Every certificate of the two pinned chains is valid until at least November 2031,
after the opening of the window. Any verification repeated after a certificate of the chain has expired sets the
verification time to the response's `genTime`. Revocation (CRL, OCSP) is not checked, as before. If an authority
changes its signer or chain, the new files are added under new names, with their SHA-256 in a dated annex pushed to the
receipts repository; the old ones are never removed, and a stamp is valid if it verifies against any pinned chain of
its authority that was recorded no later than the daily index that lists it.

## A2.3 A daily index with one authority down

Completes section 15.2 without relaxing it. The bytes of an index are fixed once it is built. A missing stamp is
requested again over the same bytes every 10 minutes for 6 hours and then every hour, without limit. The index is
committed and pushed only with both stamps. Until then no new index is built (the cut has not advanced), and the files
written meanwhile stay pending; the first index after recovery lists them. The time of each emission still comes from
its own `genTime`, never from the index. At the opening, a file listed in no verified index is not sealed evidence, as
written. Replacing an authority that does not come back needs a further dated amendment.

**How this amendment is sealed.** In the receipts repository, `amendments/A2/manifest.json` holds the SHA-256 of this
file, of the pre-registration manifest, of the A1 manifest and of the two Sectigo chain files. Its stamps are
`stamps/digicert/amendment_A2.tsr` and `stamps/sectigo/amendment_A2.tsr`, both verified and pushed before the
rehearsal starts; G3 requires both to verify. A fit keeps requiring what A1.2 says.
