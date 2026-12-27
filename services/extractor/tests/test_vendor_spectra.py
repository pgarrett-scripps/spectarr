from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from spectarr_extractor.providers.base import ProviderError
from spectarr_extractor.providers.vendor import RawbridgeProvider
from spectarr_extractor.spectra import SpectrumAccessError, SpxtacularSpectrumSource
from spectarr_extractor.vendor_spectra import _THERMO_MAGIC, open_run, scan_number


class ReadError(Exception):
    """Stands in for rawbridge.Error."""


def spectrum(index, level, native_id, *, profile=False, mobility=True):
    value = SimpleNamespace(value=1.1, unit='inverse_k0_vs_per_cm2')
    precursor = SimpleNamespace(
        mz=500.2, intensity=None, charge=2, ion_mobility=value if mobility else None,
        activation=('hcd',), collision_energy=25.0, isolation_window=(499.2, 501.2),
        isolation_target_mz=500.25, isolation_lower_offset=1.05, isolation_upper_offset=0.95,
    )
    return SimpleNamespace(
        index=index, native_id=native_id, ms_level=level, rt=2400.0 + level, polarity='positive',
        centroided=not profile, mz=np.array([200.0, 100.0]), intensity=np.array([10.0, 20.0], dtype='float32'),
        ion_mobility=SimpleNamespace(values=np.array([1.0, 1.2]), unit='inverse_k0_vs_per_cm2') if mobility else None,
        scan_ion_mobility=None, injection_time_ms=None, tic=None, scan_window=None,
        precursors=[precursor] if level > 1 else [],
    )


class FakeRun:
    format = 'Bruker TDF'

    def __init__(self, spectra):
        self.spectra = spectra
        self.closed = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def close(self):
        self.closed += 1

    def __len__(self):
        return len(self.spectra)

    def __getitem__(self, index):
        if isinstance(self.spectra[index], Exception):
            raise self.spectra[index]
        return self.spectra[index]

    def headers(self):
        return self.spectra

    def find(self, native_id):
        return next((item.index for item in self.spectra if item.native_id == native_id), None)

    def ms_level(self, level):
        return (item for item in self.spectra if item.ms_level == level)


class VendorTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'sample.d').mkdir()
        (self.root / 'sample.raw').write_bytes(_THERMO_MAGIC + b'fixture')
        self.opened = []
        self.run_ = FakeRun([
            spectrum(0, 1, 'frame=1 scan=1'),
            spectrum(1, 2, 'frame=2 scan=150-175'),
        ])

        def open_run(path, settings):
            self.opened.append((path.name, settings))
            return self.run_

        module = SimpleNamespace(Error=ReadError, open=open_run, __version__='1.2.3')
        for target in ('spectarr_extractor.vendor_spectra', 'spectarr_extractor.providers.vendor'):
            patcher = patch(f'{target}.rawbridge_module', return_value=module)
            patcher.start()
            self.addCleanup(patcher.stop)


class VendorSpectrumTests(VendorTestCase):
    def setUp(self):
        super().setUp()
        self.source = SpxtacularSpectrumSource(self.root)

    def test_native_ids_retrieve_matching_ms1_and_ms2_arrays(self):
        for level, native in ((1, 'frame=1 scan=1'), (2, 'frame=2 scan=150-175')):
            with self.subTest(level=level):
                result = self.source.read('sample.d', ms_level=level, native_id=native)
                self.assertEqual(result['metadata']['native_id'], native)
                self.assertEqual(result['metadata']['ms_level'], level)
                self.assertEqual(result['metadata']['rt'], 2400.0 + level)
                self.assertEqual(sorted(zip(result['arrays']['mz'], result['arrays']['intensity'],
                                            result['arrays']['im'])),
                                 [(100.0, 20.0, 1.2), (200.0, 10.0, 1.0)])
        precursor = result['metadata']['precursors'][0]
        self.assertEqual(precursor['precursor_mz'], 500.2)
        self.assertEqual(precursor['im_type'], 'ook0')
        self.assertEqual(precursor['intensity'], 0.0)
        self.assertEqual(result['metadata']['isolation_mz_range'], [499.2, 501.2])

    def test_levels_above_two_are_readable(self):
        self.run_ = FakeRun([spectrum(0, 2, 'scan=1'), spectrum(1, 3, 'scan=2')])
        result = self.source.read('sample.raw', ms_level=3, native_id='scan=2')
        self.assertEqual(result['metadata']['ms_level'], 3)
        self.assertEqual(self.source.browse('sample.raw', ms_level=3)['total'], 1)

    def test_one_open_run_serves_later_requests(self):
        self.source.read('sample.d', ms_level=1, index=0)
        self.source.read('sample.d', ms_level=2, index=0)
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.run_.closed, 0)

    def test_raw_keeps_profile_representation_and_picks_only_thermo_peaks(self):
        self.run_ = FakeRun([spectrum(0, 2, 'controllerType=0 controllerNumber=1 scan=2',
                                      profile=True, mobility=False)])
        result = self.source.read('sample.raw', ms_level=2, scan_number=2)
        self.assertEqual(result['metadata']['spectrum_type'], 'profile')
        self.source.read('sample.d', ms_level=2, index=0)
        self.assertEqual(self.opened, [('sample.raw', {'peak_picking': {'enabled': True}}), ('sample.d', {})])

    def test_opens_the_wiff_file_inside_a_stored_sciex_run(self):
        stored = self.root / 'stored__1.wiff'
        stored.mkdir()
        for name in ('sample.wiff', 'sample.wiff.scan'):
            (stored / name).write_bytes(b'x')
        open_run(stored)
        self.assertEqual(self.opened, [('sample.wiff', {})])

    def test_unknown_or_wrong_level_identity_does_not_substitute_another_spectrum(self):
        for native in ('missing', 'frame=2 scan=150-175'):
            with self.subTest(native=native), self.assertRaises(SpectrumAccessError) as raised:
                self.source.read('sample.d', ms_level=1, native_id=native)
            self.assertEqual(raised.exception.status, 404)

    def test_browse_and_read_share_identity_and_peak_counts(self):
        entry = self.source.browse('sample.d', ms_level=2)['items'][0]
        result = self.source.read('sample.d', ms_level=2, native_id=entry['native_id'])
        self.assertEqual(entry['peak_count'], len(result['arrays']['mz']))
        self.assertEqual(entry['scan_number'], result['metadata']['scan_number'])

    def test_scan_number_ignores_scan_ranges(self):
        self.assertEqual(scan_number('controllerType=0 controllerNumber=1 scan=42'), 42)
        self.assertIsNone(scan_number('frame=2 scan=150-175'))
        self.assertIsNone(scan_number(None))


class RawbridgeProviderTests(VendorTestCase):
    def test_selects_vendor_formats_only(self):
        provider = RawbridgeProvider()
        self.assertTrue(provider.supports(self.root / 'content-hash', 'RAW'))
        self.assertTrue(provider.supports(self.root / 'sample.d', 'vendor_directory'))
        self.assertFalse(provider.supports(self.root / 'sample.mzML', 'mzML'))
        self.assertFalse(provider.supports(self.root / 'sample.mgf', 'MGF'))

    def test_observations_keep_levels_isolation_and_mobility(self):
        observations = []
        result = RawbridgeProvider().extract(self.root / 'sample.d', on_spectrum=observations.append)
        self.assertEqual((result.parser_provider, result.parser_version), ('rawbridge', '1.2.3'))
        self.assertEqual([item.ms_level for item in observations], [1, 2])
        self.assertIsNone(observations[0].precursor_mz)
        value = observations[1]
        self.assertEqual((value.mz_min, value.mz_max, value.base_peak_mz, value.tic), (100.0, 200.0, 100.0, 30.0))
        self.assertEqual((value.precursor_mz, value.precursor_charge), (500.2, 2))
        self.assertEqual((value.isolation_target_mz, value.isolation_lower_offset, value.isolation_upper_offset),
                         (500.25, 1.05, 0.95))
        self.assertEqual((value.collision_energy, value.activation_type), (25.0, 'HCD'))
        self.assertEqual((value.ion_mobility_min, value.ion_mobility_max), (1.0, 1.2))

    def test_reports_unreadable_and_detector_spectra(self):
        self.run_ = FakeRun([spectrum(0, 1, 'scan=1'), ReadError('bad scan'), spectrum(2, 0, 'scan=3')])
        result = RawbridgeProvider().extract(self.root / 'sample.raw')
        self.assertEqual(result.qc_summary['spectrum_count'], 1)
        self.assertTrue(any('1 spectra could not be read, first error: bad scan' in text for text in result.warnings))
        self.assertTrue(any('1 UV detector' in text for text in result.warnings))

    def test_fails_when_no_spectrum_is_readable(self):
        self.run_ = FakeRun([ReadError('bad scan')])
        with self.assertRaisesRegex(ProviderError, 'bad scan'):
            RawbridgeProvider().extract(self.root / 'sample.raw')


if __name__ == '__main__':
    unittest.main()
