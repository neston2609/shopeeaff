import pytest
from test_studio import c
from app import media,elevenlabs,providers
from app.worker import classify_job_error


def test_long_cached_voice_fits_locally_without_resubmitting(tmp_path,monkeypatch):
 source=tmp_path/'voice-0.mp3';source.write_bytes(b'cached-voice-fixture');calls=[]
 monkeypatch.setattr(media,'probe',lambda path:{'format':{'duration':'16.352653'}})
 monkeypatch.setattr(media,'run',lambda args:calls.append(args))
 monkeypatch.setattr(elevenlabs,'speech',lambda *args:pytest.fail('Must reuse saved audio, never resubmit'))
 result=media.narration(tmp_path,[{'narration':'Saved narration'}],{'provider':'mock','narration_provider':'elevenlabs','narration':True,'music':False,'duration':8,'speed':1},providers.speech)
 assert result['speech_generated'] and len(result['timing_adjustments'])==1
 assert 2<result['timing_adjustments'][0]['tempo']<2.5
 assert 'atempo=2,' in calls[0][calls[0].index('-af')+1]
 assert source.read_bytes()==b'cached-voice-fixture'


def test_last_scene_uses_remaining_target_duration():
 filters,tempo=media.narration_filter(7,6,3)
 assert tempo>1 and 'atempo=' in filters
 assert media.narration_filter(5,6,3)==('apad',1.0)


def test_extreme_timing_error_is_local_and_not_uncertain():
 with pytest.raises(media.NarrationTimingFailure) as caught:media.narration_filter(40,8,0)
 safe=classify_job_error(caught.value,False,True)
 assert safe.public()['provider']=='application'
 assert safe.public()['category']=='audio_timing'
 assert safe.public()['submission_uncertain'] is False
 assert '40.0s' in str(safe)


def test_local_value_error_is_not_an_elevenlabs_provider_failure():
 safe=classify_job_error(ValueError('private processing context'),False,True)
 assert safe.public()['provider']=='application' and not safe.public()['submission_uncertain']
 assert 'private' not in str(safe)
 provider=elevenlabs.SpeechFailure('timeout',uncertain=True)
 assert classify_job_error(provider,False,True) is provider
