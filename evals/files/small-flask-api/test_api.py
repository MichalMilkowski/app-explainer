import unittest

from api import create_app


class NotesApiTest(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()

    def test_create_and_list(self):
        self.assertEqual(self.client.post("/notes", json={"text": "hi"}).status_code, 201)
        self.assertEqual(self.client.get("/notes").get_json(), [{"id": 1, "text": "hi"}])

    def test_empty_text_rejected(self):
        self.assertEqual(self.client.post("/notes", json={"text": " "}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
