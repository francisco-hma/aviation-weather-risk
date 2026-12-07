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
- **Chain.** The initial pinned Sectigo chain, versioned under A2.2, uses the trust anchor "USERTrust RSA Certification
  Authority" and the intermediates "Sectigo Public Time Stamping CA R41" and "Sectigo Public Time Stamping Root
  R46". The seal of this amendment adds the two chain files to `tsa/` of the receipts repository
  (`sectigo-cacert.pem`, `sectigo-chain.pem`); their SHA-256 are in the A2 manifest and, before the rehearsal, in
  `results/phase8/receipts_config.json`. On 2026-12-07 a response of Sectigo over the pre-registration manifest
  verified against these two files with OpenSSL 3.6.2; it is the late stamp sealed with this amendment.
- **Stated limitation:** LibreSSL 3.3.6, shipped with macOS 14.2, rejects that same response (signing-certificate
  attribute); verification uses OpenSSL 3.

## A2.2 Verifying stamps and rotating chains

For both authorities and every receipt (pre-registration, amendments, emissions and daily indexes), the signature, the
message imprint and the full certificate path, signer included, are verified at the receipt's signed `genTime` with
OpenSSL 3 (`-attime`). CRL and OCSP are not checked. Chains are pinned by version: version 1 is the DigiCert files
used for the existing seals and the two Sectigo files added by this amendment. Before a receipt that needs a new anchor
or intermediate is accepted, the new files are added under new names and a dated annex approved by the author, naming
authority, version, files and SHA-256, is pushed to the receipts repository and the push verified. Earlier versions are
never removed; a receipt is valid if it verifies against one pinned version of its authority, and the verification
record names which. A pending index keeps its bytes through a rotation. The existing DigiCert seals of the
pre-registration and A1 keep the status set out in A1.2.

## A2.3 A daily index with one authority down

Completes section 15.2 without relaxing it. At 00:30 UTC the inventory is taken under section 15.2 and the pending
index, its exact bytes and any verified stamp persist across restarts. Each missing valid stamp is requested again over
those same bytes every 10 minutes for 6 hours and then every hour, without limit. Once both stamps verify, the index,
both stamp files and every listed file are committed together. The push activity is recorded under section 15.2 and the
cut advances only after the remote commit and all listed blobs are verified; a failed push retries the same commit. The
next index is built only after that verification, and its inventory includes everything still pending, including the
files written after the inventory of the blocked index. The time of each emission comes from the `genTime` of its first
valid stamp, never from the index. At the opening, only files listed in a verified index are sealed evidence. A1.3
still requires G3 to wait for the verified index that covers the late stamps of the rehearsal. Replacing an authority
that does not come back needs a further dated amendment.

**How this amendment is sealed.** In the receipts repository, `amendments/A2/manifest.json` records the SHA-256 of
this file, of the pre-registration manifest, of the A1 manifest, of the two Sectigo chain files and of the late Sectigo
receipt stored as `stamps/sectigo/preregistration.tsr` (genTime 2026-12-07T17:18:30Z, SHA-256
`d44b99ea94d19c75269cb13bf4d7f0de985e013d666360c6e123276b699996cc`). Its stamps are
`stamps/digicert/amendment_A2.tsr` and `stamps/sectigo/amendment_A2.tsr`, both verified and pushed before the
rehearsal starts; G3 requires both to verify. A fit keeps requiring what A1.2 says.
