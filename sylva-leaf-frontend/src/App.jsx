import { useState } from 'react'
import heroImg from './assets/hero.png'
import './App.css'

function App() {
  const [step, setStep] = useState('welcome')
  const [imageSrc, setImageSrc] = useState(null)
  const [result, setResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const API_URL = import.meta.env.VITE_API_URL || 'https://sylva-leaf-backend-bsrw.onrender.com'

  const analyzeImage = async () => {
    if (!imageSrc) return
    setLoading(true)
    setError(null)
    setStep('analyzing')
    
    try {
      // Convert data URL to blob
      const res = await fetch(imageSrc)
      const blob = await res.blob()
      
      const formData = new FormData()
      formData.append('image', blob, 'image.jpg')
      
      const response = await fetch(`${API_URL}/scan`, {
        method: 'POST',
        body: formData
      })
      
      const data = await response.json()
      
      if (!response.ok) {
        throw new Error(data.error || 'Analysis failed')
      }
      
      setResult(data)
      setStep('result')
    } catch (err) {
      setError(err.message)
      setStep('upload')
    } finally {
      setLoading(false)
    }
  }

  const steps = {
    welcome: () => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Plant disease detection" />
          <h1>Sylva Leaf</h1>
          <p>Identify plant diseases from photos</p>
        </div>
        <div>
          <button className="btn-start" onClick={() => setStep('upload')}>
            Start Analysis
          </button>
        </div>
      </section>
    ),

    upload: () => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Upload plant photo" />
          <h1>Upload a Plant Photo</h1>
        </div>
        <div>
          <p>Choose a JPG, PNG, or WebP image of a plant leaf or whole plant</p>
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            onChange={e => {
              const file = e.target.files[0]
              if (file) {
                const reader = new FileReader()
                reader.onload = (e) => setImageSrc(e.target.result)
                reader.readAsDataURL(file)
              }
            }}
          />
          {imageSrc && (
            <div style={{marginTop: '1rem'}}>
              <img src={imageSrc} alt="Preview" style={{maxWidth: '200px', maxHeight: '200px', borderRadius: '8px'}} />
              <br />
              <button className="btn-start" onClick={analyzeImage} disabled={loading}>
                {loading ? 'Analyzing...' : 'Analyze'}
              </button>
              {error && <p style={{color: 'red', marginTop: '0.5rem'}}>{error}</p>}
            </div>
          )}
          <button className="btn-back" onClick={() => { setStep('welcome'); setImageSrc(null); }}>
            Back
          </button>
        </div>
      </section>
    ),

    analyzing: () => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Analyzing..." />
          <h1>Analyzing</h1>
        </div>
        <div>
          <p>Analyzing your plant image...</p>
          <div className="spinner"></div>
        </div>
      </section>
    ),

    result: (data) => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Result" />
          <h1>Analysis Result</h1>
        </div>
        <div>
          {data && (
            <div className="result-card">
              <h2>Plant: {data.plant || 'Unknown'}</h2>
              <div className="disease-info">
                <div>
                  <strong>Disease:</strong> {data.disease || 'Unknown'}
                  <span className="severity">{data.severity || 'Unknown'}</span>
                </div>
                <div>
                  <strong>Cause:</strong> {data.cause || 'No cause detected'}
                </div>
              </div>
              <div className="treatments">
                <h3>Organic Treatments:</h3>
                <ul>
                  {data.organic && data.organic.length > 0 ? (
                    data.organic.map((t, i) => <li key={i}>{t}</li>)
                  ) : (
                    <li>None detected</li>
                  )}
                </ul>
                <h3>Chemical Treatments:</h3>
                <ul>
                  {data.chemical && data.chemical.length > 0 ? (
                    data.chemical.map((t, i) => <li key={i}>{t}</li>)
                  ) : (
                    <li>None detected</li>
                  )}
                </ul>
                <h3>Prevention Tips:</h3>
                <ul>
                  {data.prevention && data.prevention.length > 0 ? (
                    data.prevention.map((t, i) => <li key={i}>{t}</li>)
                  ) : (
                    <li>None detected</li>
                  )}
                </ul>
              </div>
            </div>
          )}
          <button className="btn-restart" onClick={() => { setStep('welcome'); setImageSrc(null); setResult(null); }}>
            Analyze Another
          </button>
          <button className="btn-back" onClick={() => { setStep('welcome'); setImageSrc(null); setResult(null); }}>
            Back
          </button>
        </div>
      </section>
    ),
  }

  if (!imageSrc && step !== 'welcome') {
    return steps.welcome()
  }

  return steps[step] ? steps[step](result) : null
}

export default App
