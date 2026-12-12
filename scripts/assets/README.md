# Travel page imagery

`chengdu-anshun.jpg`: Chengdu Anshun Bridge by **Zain Lee**.

- Original: https://unsplash.com/photos/ogCzbpkxdK4
- License: https://unsplash.com/license (free to use under the Unsplash License)
- Source delivery: `https://images.unsplash.com/photo-1575386867460-c9f9ce28faf0?auto=format&fit=crop&w=2200&q=85&fm=jpg`
- Downloaded 2026-10-21 for the local travel page. Photo credit is included in its footer.

This is destination cover imagery, not evidence that the itinerary visits the bridge. The builder embeds the image so the generated HTML works offline. Keep the reusable asset in Git; generated reports remain ignored.

The studio uses two original generated watercolor illustrations, `jiangnan.jpg` for the panoramic masthead and `postcards.jpg` for Chengdu, Suzhou and Dali. The three paintings share one sheet. The studio crops it with CSS and embeds the artwork in offline files. Illustrations are decorative, not map evidence.

`suzhou.jpg` is an original generated watercolor panorama for the Suzhou journal. The canal scene is decorative. It does not add any stops to the itinerary.

The same series includes `guangxi.jpg` (karst hills and river), `coast.jpg`
(southern shoreline), `oldtown.jpg` (city walls), and `rail.jpg` (a train
in the countryside). These original generated illustrations are embedded
in the HTML. The library uses the same selection and crops the focal area.
To extend the set, add a 3:1 JPEG with open space on the left and register
its cover, destinations or landmarks in `scripts/studio/render.py`.

When available, online photos come from sightseeing POIs already returned
by Amap. For destinations without matching artwork the first eligible photo
overlays the railway illustration. No images are requested by the agent or
added to its observations. The browser loads these external photos directly.
The embedded illustration remains usable offline.
