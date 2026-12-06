import base64,io,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
from PIL import Image
from awe.course_visual import question_images
from awe.course_ai import ModelClient


class VisualInputTests(unittest.TestCase):
    def test_whole_images_are_labeled_and_only_referenced_media_is_sent(self):
        with tempfile.TemporaryDirectory() as raw:
            path=Path(raw)/'circuit.png';im=Image.new('RGB',(352,144),'white');im.paste('red',(345,0,352,144));im.save(path)
            question={'id':'12','body_html':'<p><img src="media/circuit.png"></p>','answer_html':'<p>答案A</p>',
                'media':{'media/circuit.png':str(path),'unreferenced':str(Path(raw)/'missing.png')}}
            images=question_images([question]);self.assertEqual(len(images),1);self.assertIn('Q12 body',images[0]['label'])
            board=Image.open(io.BytesIO(base64.b64decode(images[0]['url'].split(',',1)[1])))
            pixels=board.tobytes()
            self.assertGreater(sum(1 for i in range(0,len(pixels),3) if pixels[i]>200 and pixels[i+1]<50 and pixels[i+2]<50),1000)
            question['body_html']='<img src="missing">'
            with self.assertRaises(ValueError):question_images([question])
    def test_image_content_is_actually_in_the_api_request_and_text_only_models_are_distinguished(self):
        settings={'base_url':'https://api.deepseek.com','model':'deepseek-flash'}
        client=ModelClient(settings=settings);self.assertTrue(client.supports_images())
        client.request=Mock(return_value={'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}]})
        client.complete('原题数据',images=[{'label':'Q12 body','url':'data:image/png;base64,fixture'}])
        payload=client.request.call_args.kwargs['json'];content=payload['messages'][1]['content']
        self.assertEqual(content[-1]['type'],'image_url');self.assertEqual(content[-2]['text'],'Q12 body')
        self.assertFalse(ModelClient(settings={**settings,'model':'deepseek-v4-pro'}).supports_images())


if __name__=='__main__':unittest.main()
