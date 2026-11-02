'use client';

import {createContext,forwardRef,useContext,useEffect,useState,type ReactNode} from 'react';
import {AnimatePresence,motion,MotionConfig,useReducedMotion,type HTMLMotionProps} from 'framer-motion';
import {cn} from '@/lib/utils';

const MotionEnabled=createContext(false);
const spring={type:'spring' as const,stiffness:360,damping:32,mass:.8};
export function StudioMotion({children}:{children:ReactNode}){
 const reduced=useReducedMotion();
 const [visible,setVisible]=useState(true);
 useEffect(()=>{const update=()=>setVisible(!document.hidden);update();document.addEventListener('visibilitychange',update);return()=>document.removeEventListener('visibilitychange',update);},[]);
 return <MotionConfig reducedMotion="user"><MotionEnabled.Provider value={!reduced&&visible}><div className="studio-shell" data-motion-paused={!visible||undefined}>{children}</div></MotionEnabled.Provider></MotionConfig>;
}
export const MotionCard=forwardRef<HTMLElement,HTMLMotionProps<'article'>>(function MotionCard({className,children,...props},ref){
 const enabled=useContext(MotionEnabled);
 return <motion.article ref={ref} layout={enabled?'position':false} initial={enabled?{opacity:0,y:12}:false} animate={{opacity:1,y:0}} exit={enabled?{opacity:0,scale:.97}:undefined} transition={enabled?spring:{duration:0}} className={cn('studio-card',className)} {...props}>{children}</motion.article>;
});
export function MotionPanel({active=true,children,className,id,...props}:HTMLMotionProps<'div'>&{active?:boolean}){
 const enabled=useContext(MotionEnabled);
 return <motion.div {...props} id={id} hidden={!active} initial={false} animate={{opacity:active?1:0,y:enabled&&!active?10:0}} transition={enabled?{duration:.3,ease:[.22,1,.36,1]}:{duration:0}} className={className}>{children}</motion.div>;
}
export function Selection({id,dark=false}:{id:string;dark?:boolean}){
 const enabled=useContext(MotionEnabled);
 return <motion.span aria-hidden="true" layoutId={enabled?id:undefined} transition={enabled?spring:{duration:0}} className={cn('studio-selection',dark&&'studio-selection-dark')}/>;
}
export function MotionValue({children}:{children:ReactNode}){
 const enabled=useContext(MotionEnabled);
 return <motion.span key={String(children)} initial={enabled?{opacity:.4,y:4}:false} animate={{opacity:1,y:0}} transition={{duration:enabled?.18:0}} className="inline-block tabular-nums">{children}</motion.span>;
}
export {AnimatePresence as StudioPresence};
