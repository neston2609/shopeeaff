'use client';
import {useState} from 'react';
export default function ProductImageImport({urls,productId,disabled,onImport}:{urls:string[];productId?:string;disabled:boolean;onImport:(urls:string[])=>void}){
 const [selected,setSelected]=useState<string[]>([]),[authorized,setAuthorized]=useState(false);
 if(!urls.length)return null;
 return <section className="callout"><h3>Product images from Chrome</h3><p>Select only images of this product. Importing saves copies to your media storage.</p><div className="import-image-grid">{urls.map((url,i)=><label key={url}><img src={url} alt={'Candidate product image '+(i+1)} referrerPolicy="no-referrer"/><span><input type="checkbox" checked={selected.includes(url)} onChange={e=>setSelected(e.target.checked?[...selected,url]:selected.filter(x=>x!==url))}/> Image {i+1}</span></label>)}</div><label className="check"><input type="checkbox" checked={authorized} onChange={e=>setAuthorized(e.target.checked)}/>I am authorized to use the selected product images.</label>{!productId&&<p>Save Product first, then import selected images.</p>}<button type="button" disabled={disabled||!productId||!authorized||!selected.length} onClick={()=>onImport(selected)}>Import Selected Images</button></section>
}
