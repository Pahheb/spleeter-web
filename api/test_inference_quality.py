from django.test import TestCase, override_settings
from django.core.files.base import ContentFile
from rest_framework.test import APIClient
from . import fission as sf, inference_quality as iq, render_queue as rq
from .models import RenderJob, SourceTrack, SourceFile
import uuid
import tempfile


@override_settings(DEFORMER_ENABLED=True, STEM_FISSION_ENABLED=True, DEFORMER_OVERLAP=.5)
class QualityRequests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        options = override_settings(MEDIA_ROOT=folder.name, DEFAULT_FILE_STORAGE='api.storage.FileSystemStorage')
        options.enable()
        self.addCleanup(options.disable)
        self.client = APIClient()
        self.track = SourceTrack.objects.create(source_file=SourceFile.objects.create(
            file=ContentFile(b'original', name='quality.wav')))
        self.profile = dict(env={}, cache=False, precision={'deformer': dict(default='fp16')}, fission=['bf16', 'fp32'])
        rq.recover(uuid.uuid4(), self.profile)

    def post(self, model, args, status=400, kind='dynamic'):
        body = dict(source_track=str(self.track.id), separator=model, bitrate=0, separator_args=args)
        if kind == 'static':
            body['parts'] = ['bass']
        response = self.client.post(f'/api/mix/{kind}/', body, format='json')
        self.assertEqual(response.status_code, status, response.content)
        if status == 201:
            return RenderJob.objects.get(id=response.json()['render']['id'])

    def test_api_gates(self):
        for kind in ('static', 'dynamic'):
            for model, args in [('deformer', dict(checkpoint='s', mode=4, overlap=.375)),
                                ('htdemucs', dict(random_shifts=3)), ('htdemucs_ft', dict(random_shifts=True)),
                                ('spleeter', dict(overlap=.5)), ('bs_roformer', dict(overlap=.25)),
                                ('bs_roformer', dict(stride=281600)), (sf.SMALL, dict(refinement_passes=1)),
                                (sf.LARGE, dict(overlap=.75, refinement_passes=1)),
                                (sf.LARGE, dict(overlap=.5, refinement_passes=2)),
                                (sf.SMALL, dict(quality='medium', overlap=.5))]:
                self.post(model, args, kind=kind)

    def test_canonical(self):
        job = self.post(sf.LARGE, dict(overlap=.5, refinement_passes=3), 201)
        self.assertEqual(job.specification['quality']['passes'], 3)
        self.post(sf.LARGE, dict(quality='high'))
        self.post('bs_roformer', dict(random_shifts=0), 201)
        self.post('bs_roformer', dict(overlap=.5))
        self.assertEqual(self.post('htdemucs_ft', dict(random_shifts=2), 201).specification['quality']['shifts'], 2)

    def test_frozen(self):
        caps = self.client.get('/api/models/').json()['quality']
        self.assertEqual(caps['deformer']['s']['overlaps'], [.5])
        self.assertEqual(caps[sf.LARGE]['presets']['highest']['refinement_passes'], 3)
        job = self.post('deformer', dict(checkpoint='s', mode=4), 201)
        with override_settings(DEFORMER_OVERLAP=.25):
            rq.recover(uuid.uuid4(), dict(env={}))
            job.refresh_from_db()
            self.assertEqual(job.specification['quality']['stride'], 88200)
            self.assertEqual(job.specification['resolved_precision'], 'fp16')
            self.assertEqual(iq.choices('deformer', 's')['default_overlap'], .25)
