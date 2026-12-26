/**
 * Virtual decorative desktop files for Audiobook Studio 98.
 * Strictly virtual in-memory documents — never reads, writes, or deletes host filesystem files.
 */

export const VIRTUAL_FILES = [
  {
    id: 'readme-1998',
    filename: 'README_1998.TXT',
    folder: 'desktop',
    hidden: false,
    size: '1.4 KB',
    modified: '1998-10-29 17:42',
    kind: 'Text Document',
    content: `AUDIOBOOK STUDIO 98 — DIGITAL NARRATION SYSTEM
Imaginary Multimedia Corporation (Tokyo / Palo Alto)
Luca Alberti Edition • Build 98.4.LA

THANK YOU FOR INSTALLING AUDIOBOOK STUDIO 98.

Getting Started:
  1. Drag and drop an EPUB, PDF, TXT, or Markdown book into the main window.
  2. Choose Italiano (Voxtral Italiano) or English (Voxtral English).
  3. Click "Convert to Audiobook" and wait for Studio to verify and deliver the M4B.

Notes on Quiet Operation:
  - All visual themes, Dream Mode scenes, and desktop utilities run locally
    on your Mac and never occupy synthesis-server GPU resources.
  - Right-click the desktop to change wallpaper or reveal hidden files.
  - If you hear the faint hum of an empty shopping mall fountain, that is
    normal for late autumn 1998.

Literature for a future that never happened.`,
  },
  {
    id: 'letter-1998',
    filename: 'LETTER_FROM_1998.TXT',
    folder: 'documents',
    hidden: false,
    size: '0.6 KB',
    modified: '1998-12-14 21:05',
    kind: 'Text Document',
    content: `Dear Luca,

If this message reaches you, the future has apparently arrived.

We were promised flying cars.
Instead, computers learned how to read books aloud.

We consider this an acceptable outcome.

Imaginary Multimedia Corporation
December 1998`,
  },
  {
    id: 'luca-edition-nfo',
    filename: 'LUCA_ALBERTI_EDITION.NFO',
    folder: 'documents',
    hidden: false,
    size: '0.9 KB',
    modified: '1998-11-18 14:20',
    kind: 'Edition Information',
    content: `============================================================
  AUDIOBOOK STUDIO 98 — LUCA ALBERTI EDITION
  Serial No. IMC-98-LA  •  Collector Multimedia Release
============================================================

  Narration System : Voxtral TTS (Voxtral Italiano / Voxtral English)
  Desktop Shell    : Windows 98 Geometry + Vaporwave Edition
  Archive Policy   : 100% Offline UI / Zero Cloud Telemetry
  Prepared For     : Luca Alberti

  "Your books, preserved in sound."`,
  },
  {
    id: 'y2k-report',
    filename: 'Y2K_REPORT.TXT',
    folder: 'documents',
    hidden: false,
    size: '0.8 KB',
    modified: '1998-11-30 09:15',
    kind: 'Internal Compliance Memo',
    content: `IMAGINARY MULTIMEDIA CORPORATION
YEAR 2000 READINESS ASSESSMENT — SUMMARY

Date: November 30, 1998
Prepared by: Office of Chronological Continuity

Findings:
  1. Audiobook Studio 98 handles the transition to January 1, 2000
     without losing chapter bookmarks or acoustic calibration.
  2. Internal corporate aesthetics, however, remain permanently
     anchored to October 1998 by executive order.
  3. No further action is required.`,
  },
  {
    id: 'do-not-delete',
    filename: 'DO_NOT_DELETE.TXT',
    folder: 'documents',
    hidden: true,
    size: '0.3 KB',
    modified: '1998-01-01 00:00',
    kind: 'Hidden Text Document',
    content: `Nobody remembers what this file does.

It has been present on every computer since 1998.

We recommend leaving it alone.`,
  },
  {
    id: 'memories-dat',
    filename: 'MEMORIES.DAT',
    folder: 'documents',
    hidden: true,
    size: '74.0 MB (Virtual)',
    modified: '1998-08-24 19:33',
    kind: 'Archive Data File',
    content: `MEMORIES.DAT — VIRTUAL ARCHIVE INSPECTOR

Archive status: partially recovered.

Contents: summer afternoons, obsolete technology, unfinished books,
and several things you cannot quite remember.

Checksum: 0x1998CAFE (read-only)`,
  },
  {
    id: 'dreams-backup',
    filename: 'DREAMS_BACKUP.ZIP',
    folder: 'documents',
    hidden: true,
    size: '12.4 MB (Virtual)',
    modified: '1998-09-19 23:48',
    kind: 'Compressed Archive',
    content: `DREAMS_BACKUP.ZIP — ARCHIVE CONTENTS (READ-ONLY)

  01_digital_ocean_sunset.bmp       3,145 KB   [Stored]
  02_crystal_plaza_fountain.wav     4,820 KB   [Stored]
  03_marble_bust_atrium.tga         2,190 KB   [Stored]
  04_unbuilt_hardware_sketches.txt    118 KB   [Stored]

Note: Archive is decorative and remains sealed in 1998.`,
  },
  {
    id: 'last-transmission',
    filename: 'LAST_TRANSMISSION.TXT',
    folder: 'documents',
    hidden: true,
    size: '0.5 KB',
    modified: '1998-12-31 23:59',
    kind: 'Hidden Text Document',
    content: `SIGNAL LOG — YOKOHAMA RELAY STATION #4
TIMESTAMP: 1998-12-31 23:59:12 JST

Carrier wave steady at 56,000 bps.
Atrium lights dimmed to 40%.
All audiobooks verified and shelved.

If anyone is still listening: keep the voice unhurried.`,
  },
];

export const RECYCLE_BIN_ITEMS = [
  {
    id: 'rb-1',
    filename: 'OLD_MODEM_DRIVERS.TMP',
    origin: 'C:\\IMC98\\TEMP',
    deletedAt: '1998-10-12',
    size: '148 KB',
    content: `Temporary driver cache from Ocean Modem 56K setup.\nSafe to ignore forever.`,
  },
  {
    id: 'rb-2',
    filename: 'DRAFT_Y2K_APOLOGY.DOC',
    origin: 'C:\\IMC98\\PR',
    deletedAt: '1998-11-04',
    size: '24 KB',
    content: `Unused press draft: "In the unlikely event that the year 2000 arrives early, please rewind your cassette."`,
  },
];

export function getVirtualFileById(id) {
  return VIRTUAL_FILES.find((f) => f.id === id) || RECYCLE_BIN_ITEMS.find((f) => f.id === id) || null;
}
