import unittest
from feed_builder import extract_links, parse_detail, validate

class FeedTests(unittest.TestCase):
 def test_links(self):
  html='<a href="/vehicle/used-2027-Ford-F450-1FT8W4DM1VEC05424/">2027 Ford F450 Platinum</a>'
  self.assertEqual(len(extract_links(html)),1)
 def test_recover_2020_f350_only_when_listing_visible(self):
  url='https://www.crownmotorspdx.com/vehicle/used-2020-Ford-F350SuperDutyCrew-Platinum22Hostile37MT-Gladstone-OR-1FT8W3BT8LEE80788/'
  name='2020 Ford F350 Super Duty Crew Platinum 22" Hostile 37" MT'
  html='<div>USED|E80788</div><h2>'+name+'</h2>'
  self.assertIn(url, extract_links(html))
  self.assertNotIn(url, extract_links('<h2>'+name+'</h2>'))
  self.assertNotIn(url, extract_links('<div>USED|E80788</div>'))
 def test_detail(self):
  html='''<html><head><meta property="og:image" content="https://imagesdl.dealercenter.net/1024/768/202605-3b6b3c8e4fb24038a64ee449c9bb54e4/202611-0e9a0eca01d0422e84bc0fe8052f609e.jpg"><meta name="description" content="Crown Signature Reserve truck"></head><body><h1>2027 Ford F450 Platinum</h1><p>Sale price $122,900</p><div>VIN 1FT8W4DM1VEC05424</div></body></html>'''
  row=parse_detail(html,'https://www.crownmotorspdx.com/vehicle/used-2027-Ford-F450-1FT8W4DM1VEC05424/')
  self.assertFalse(validate([row]));self.assertEqual(row['availability'],'unknown')
  self.assertEqual(row['price'],'122900.00 USD')
 def test_hummer_detail(self):
  html='''<html><head><meta property="og:image" content="https://imagesdl.dealercenter.net/1024/768/hummer-truck-fixture.jpg"><meta name="description" content="2005 Hummer H2 SUT"></head><body><h1>2005 HUMMER H2 SUT</h1><p>Sale price $22,900</p><div>VIN 5GRGN22U15H109182</div></body></html>'''
  row=parse_detail(html,'https://www.crownmotorspdx.com/vehicle/used-2005-HUMMER-H2-SUT-Gladstone-OR-5GRGN22U15H109182/')
  self.assertEqual(row['brand'].lower(),'hummer')
  self.assertEqual(row['item_id'],'5GRGN22U15H109182')
  self.assertEqual(row['price'],'22900.00 USD')
  self.assertEqual(row['target_countries'],['US'])
  self.assertFalse(validate([row]))
 def test_no_picture_fails(self):
  html='<h1>2027 Ford F450</h1><p>Sale price $122,900</p>'
  row=parse_detail(html,'https://www.crownmotorspdx.com/vehicle/used-2027-Ford-F450-1FT8W4DM1VEC05424/')
  self.assertTrue(any('image_url' in e for e in validate([row])))


 def test_silver_reserve_video_and_build_sheet_choose_photo_three(self):
  preview='https://imagesdl.dealercenter.net/1024/768/preview.jpg'
  sheet='https://imagesdl.dealercenter.net/1024/768/sheet.jpg'
  truck='https://imagesdl.dealercenter.net/1024/768/exterior.jpg'
  html=f'''<h1>2027 Ford F450 Signature Reserve</h1>
  <img alt="2027 Ford F450 Signature Reserve video preview" src="{preview}">
  <img alt="2027 Ford F450 Signature Reserve - Image 1" src="{preview}">
  <img alt="2027 Ford F450 Signature Reserve - Image 2" src="{sheet}">
  <img alt="2027 Ford F450 Signature Reserve - Image 3" src="{truck}">'''
  from feed_builder import soup_from, direct_image
  self.assertEqual(direct_image(soup_from(html),vin='1FT8W4DM1VEC05424'),truck)

 def test_silver_reserve_fails_without_approved_photo(self):
  preview='https://imagesdl.dealercenter.net/1024/768/preview.jpg'
  sheet='https://imagesdl.dealercenter.net/1024/768/sheet.jpg'
  html=f'''<h1>2027 Ford F450 Signature Reserve</h1>
  <img alt="2027 Ford F450 Signature Reserve video preview" src="{preview}">
  <img alt="2027 Ford F450 Signature Reserve - Image 1" src="{preview}">
  <img alt="2027 Ford F450 Signature Reserve - Image 2" src="{sheet}">'''
  from feed_builder import soup_from, direct_image
  self.assertIsNone(direct_image(soup_from(html),vin='1FT8W4DM1VEC05424'))

 def test_other_vehicle_does_not_select_untested_promo_graphic(self):
  original='https://imagesdl.dealercenter.net/1024/768/cadillac-original.jpg'
  promotion='https://imagesdl.dealercenter.net/1024/768/cadillac-advertisement.jpg'
  html=f'''<meta property="og:image" content="{original}">
  <h1>2026 Cadillac Escalade</h1>
  <img alt="2026 Cadillac Escalade video preview" src="{original}">
  <img alt="2026 Cadillac Escalade - Image 2" src="{promotion}">'''
  from feed_builder import soup_from, direct_image
  self.assertEqual(direct_image(soup_from(html),vin='1GYS9GKL2TR310580'),original)

 def test_lexus_actual_title_and_structured_make(self):
  import json
  vin='JTHGZ1B23M5045045'
  title='2021 Lexus Is IS 350 F SPORT'
  obj={'@type':'Vehicle','vehicleIdentificationNumber':vin,'manufacturer':{'@type':'Organization','name':'Lexus'}}
  html=f'<script type="application/ld+json">{json.dumps(obj)}</script><h1>{title}</h1><p>Sale price $36,900</p><meta name="description" content="Lexus F SPORT"><meta property="og:image" content="https://imagesdl.dealercenter.net/1024/768/lexus.jpg">'
  row=parse_detail(html,f'https://www.crownmotorspdx.com/vehicle/used-2021-Lexus-Is-{vin}/')
  self.assertEqual(row['brand'],'Lexus')
  self.assertEqual(row['item_id'],vin)
  self.assertEqual(row['price'],'36900.00 USD')
  self.assertFalse(validate([row]))

 def test_future_make_from_vin_matched_vehicle_schema(self):
  import json
  from feed_builder import identify_brand, soup_from
  vin='JTHGZ1B23M5045045'
  obj={'@type':['Product','Vehicle'],'vehicleIdentificationNumber':vin,'manufacturer':{'name':'Example Motors'}}
  soup=soup_from(f'<script type="application/ld+json">{json.dumps(obj)}</script>')
  self.assertEqual(identify_brand(soup,'2026 Example Motors Model X',vin),'Example Motors')
  self.assertIsNone(identify_brand(soup,'2026 Example Motorsports Model X',vin))
  self.assertIsNone(identify_brand(soup,'2026 Lexus IS 350',vin))
  self.assertIsNone(identify_brand(soup,'2026 Example Motors Model X','5GRGN22U15H109182'))

 def test_conflicting_vin_matched_metadata_is_rejected(self):
  import json
  from feed_builder import identify_brand, soup_from
  vin='JTHGZ1B23M5045045'
  obj={'@type':'Vehicle','vehicleIdentificationNumber':vin,'manufacturer':{'name':'Lexus'},'brand':{'name':'Toyota'}}
  self.assertIsNone(identify_brand(soup_from(f'<script type="application/ld+json">{json.dumps(obj)}</script>'),'2021 Lexus IS',vin))

 def test_title_fallback_recognizes_legacy_and_multiword_makes(self):
  from feed_builder import identify_brand, soup_from
  vin='JTHGZ1B23M5045045'
  soup=soup_from('')
  for title, make in [('2021 Lexus IS 350','Lexus'),('1998 Land Rover Discovery','Land Rover'),('2026 Mercedes-Benz G-Class','Mercedes-Benz'),('2005 HUMMER H2','HUMMER'),('2026 GMC Sierra','GMC')]:
   with self.subTest(title=title):
    self.assertEqual(identify_brand(soup,title,vin),make)
  self.assertIsNone(identify_brand(soup,'2026 Unknown Vehicle',vin))
  self.assertIsNone(identify_brand(soup,'2026 Fordham Car',vin))
  self.assertIsNone(identify_brand(soup,'2021 Lexus IS',None))

 def test_unrelated_dealer_schema_not_used_as_make(self):
  import json
  from feed_builder import identify_brand, soup_from
  vin='JTHGZ1B23M5045045'
  obj={'@type':'AutoDealer','vehicleIdentificationNumber':vin,'manufacturer':{'name':'Example Motors'}}
  soup=soup_from(f'<script type="application/ld+json">{json.dumps(obj)}</script>')
  self.assertIsNone(identify_brand(soup,'2026 Example Motors Model X',vin))
  self.assertEqual(identify_brand(soup,'2021 Lexus IS',vin),'Lexus')

if __name__=='__main__':unittest.main()
