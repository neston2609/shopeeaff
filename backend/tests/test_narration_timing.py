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
 assert result['timing_adjustments'][0]['tempo']==1
 assert result['duration']>16.35 and result['scene_durations'][0]>16.35
 assert calls[0][calls[0].index('-af')+1]=='apad'
 assert source.read_bytes()==b'cached-voice-fixture'


def test_last_scene_uses_remaining_target_duration():
 filters,tempo=media.narration_filter(7,6,3)
 assert tempo==1 and filters=='apad'
 assert media.narration_filter(5,6,3)==('apad',1.0)


def test_long_narration_is_not_sped_up_or_rejected():
 assert media.narration_filter(40,8,0)==('apad',1.0)
 with pytest.raises(media.ProcessingFailure):media.narration_filter(float('nan'),8,0)


def test_local_value_error_is_not_an_elevenlabs_provider_failure():
 safe=classify_job_error(ValueError('private processing context'),False,True)
 assert safe.public()['provider']=='application' and not safe.public()['submission_uncertain']
 assert 'private' not in str(safe)
 provider=elevenlabs.SpeechFailure('timeout',uncertain=True)
 assert classify_job_error(provider,False,True) is provider

def test_short_speech_trims_video_instead_of_inserting_long_silence(tmp_path,monkeypatch):
 (tmp_path/'voice-0.mp3').write_bytes(b'fixture')
 monkeypatch.setattr(media,'probe',lambda path:{'format':{'duration':'2.5'}})
 calls=[];monkeypatch.setattr(media,'run',lambda args:calls.append(args))
 result=media.narration(tmp_path,[{'narration':'Short'}],{'provider':'mock','narration_provider':'elevenlabs','narration':True,'music':False,'duration':8},providers.speech,allow_generation=False)
 assert 2.5<result['duration']<3
 assert result['timing_adjustments'][0]['kind']=='video_trimmed'
 assert result['timing_adjustments'][0]['tempo']==1
 assert not any('atempo=' in str(arg) for args in calls for arg in args)


def test_local_retime_cannot_generate_missing_audio(tmp_path,monkeypatch):
 monkeypatch.setattr(elevenlabs,'speech',lambda *args:pytest.fail('Paid calls are prohibited during local retiming'))
 with pytest.raises(media.ProcessingFailure,match='never submits'):
  media.narration(tmp_path,[{'narration':'Missing'}],{'provider':'mock','narration_provider':'elevenlabs','narration':True,'music':False,'duration':8},providers.speech,allow_generation=False)
